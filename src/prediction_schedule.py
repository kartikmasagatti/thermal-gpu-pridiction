"""Exclusive staged rolling prediction scheduler for ECO-DC.

At every stage boundary, the model for that observation window takes over.
Only that model runs until the next, longer window becomes available. It is
refreshed every 10 seconds using its own latest N one-second rows.
"""
from __future__ import annotations


def select_active_window(completed_seconds: int, windows_s) -> int | None:
    """Return the longest model window whose first-trigger threshold is met."""
    completed = int(completed_seconds)
    if completed < 0:
        raise ValueError("completed_seconds cannot be negative")
    windows = sorted({int(value) for value in windows_s})
    if any(window <= 0 for window in windows):
        raise ValueError("every model window must be a positive integer")
    eligible = [window for window in windows if window <= completed]
    return eligible[-1] if eligible else None


def active_model_due(completed_seconds: int, active_window_s: int | None,
                     interval_s: int = 10) -> bool:
    """Return True when the one active model should predict at this second.

    The active model first predicts when ``completed_seconds == window`` and
    then refreshes at window + interval, window + 2*interval, etc.
    """
    completed = int(completed_seconds)
    interval = int(interval_s)
    if interval <= 0:
        raise ValueError("interval_s must be a positive integer")
    if active_window_s is None:
        return False
    window = int(active_window_s)
    if window <= 0:
        raise ValueError("active_window_s must be a positive integer")
    return completed >= window and (completed - window) % interval == 0


def latest_window(rows: list[dict], window_s: int) -> list[dict]:
    """Return exactly the most recent N one-second rows, or [] until available."""
    window = int(window_s)
    if window <= 0:
        raise ValueError("window_s must be positive")
    if len(rows) < window:
        return []
    return list(rows[-window:])


def model_to_run_at(completed_seconds: int, windows_s, interval_s: int = 10) -> int | None:
    """Return the single model allowed to run at this tick, or None.

    The longest eligible model owns the stage. Shorter models are never
    returned once a longer model's threshold has been reached.
    """
    active = select_active_window(completed_seconds, windows_s)
    return active if active_model_due(completed_seconds, active, interval_s) else None
