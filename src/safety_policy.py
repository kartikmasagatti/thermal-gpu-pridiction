"""PC-side gate for the operator's explicit recoverable-fault disarm.

This helper does not declare a fan healthy. It only decides whether the UI may
send an explicit arm=False command so the ESP32 can shut the heater off and
return the controller to its disarmed state. The ESP32 independently requires
fresh tach pulses before enabling heater PWM after a later cooling demand.
"""
from __future__ import annotations

import math
from typing import Any


def can_clear_recovered_fault(
    telemetry: dict[str, Any] | None,
    *,
    link_connected: bool,
    link_ready: bool,
    sequence_synced: bool,
    cutoff_c: float,
) -> bool:
    """Return whether a safe explicit disarm may clear a recoverable latch.

    Intentionally does NOT require fan_ok: a FAN_TACH_FAILSAFE is exactly the
    state in which RPM may be zero. Clearing here means DISARMED with heater
    OFF; it is not permission to heat or to treat the fan as operational.
    """
    if not (link_connected and link_ready and sequence_synced):
        return False
    if not isinstance(telemetry, dict):
        return False
    if telemetry.get("requires_rearm") is not True:
        return False
    if telemetry.get("sensor_ok") is not True:
        return False
    if telemetry.get("pwm_init_ok") is not True:
        return False
    if telemetry.get("safety_state") in {"RIG_OVER_TEMP_LOCKOUT", "PWM_INIT_FAILSAFE"}:
        return False
    try:
        temperature = float(telemetry.get("sensor_temp_c"))
        cutoff = float(cutoff_c)
    except (TypeError, ValueError):
        return False
    if not math.isfinite(temperature) or not math.isfinite(cutoff):
        return False
    return temperature < cutoff
