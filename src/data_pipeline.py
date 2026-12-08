"""CSV loading, feature mapping, and one-second GPU telemetry replay preparation."""
from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
import math
import re
from typing import Any

import numpy as np
import pandas as pd

from config import settings as S


class DataFileError(ValueError):
    pass


def read_csv_bytes(raw: bytes) -> pd.DataFrame:
    """Read CSV text, including CSV files that were mistakenly given an .xls suffix."""
    last_error: Exception | None = None
    for enc in ("utf-8-sig", "cp1252", "latin1"):
        try:
            frame = pd.read_csv(BytesIO(raw), encoding=enc)
            if frame.empty:
                raise DataFileError("The uploaded CSV has no data rows.")
            return frame
        except UnicodeDecodeError as exc:
            last_error = exc
        except pd.errors.ParserError as exc:
            raise DataFileError(
                "This file could not be read as CSV. Upload the CSV export, not an Excel workbook."
            ) from exc
    raise DataFileError(f"Could not decode CSV file: {last_error}")


def _norm(value: Any) -> str:
    s = str(value).replace("\ufeff", "").strip().casefold()
    s = s.replace("µ", "u")
    s = re.sub(r"\s+", " ", s)
    return s


def auto_map_columns(columns) -> dict[str, str | None]:
    """Map common nvidia-smi and HWiNFO column names to the seven model features."""
    original = {_norm(c): str(c) for c in columns}
    mapping = {}
    for key, aliases in S.COLUMN_ALIASES.items():
        found = None
        for alias in aliases:
            norm_alias = _norm(alias)
            if norm_alias in original:
                found = original[norm_alias]
                break
        mapping[key] = found
    return mapping


def _numeric(series: pd.Series) -> pd.Series:
    txt = series.astype("string").str.strip().str.replace(",", "", regex=False)
    extracted = txt.str.extract(r"^\s*([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)", expand=False)
    return pd.to_numeric(extracted, errors="coerce")


def _numeric_time(series: pd.Series) -> pd.Series | None:
    x = pd.to_numeric(series, errors="coerce")
    if x.notna().sum() >= 2 and x.dropna().nunique() >= 2:
        x = x.astype(float)
        # Detect Unix milliseconds or microseconds by their step size, not epoch magnitude.
        delta = x.diff().abs().replace(0, np.nan).dropna()
        med = float(delta.median()) if not delta.empty else 0.0
        scale = 1_000_000.0 if med > 100_000 else 1_000.0 if med > 100 else 1.0
        return (x - x.dropna().iloc[0]) / scale
    parsed = pd.to_datetime(series, errors="coerce", utc=True)
    if parsed.notna().sum() >= 2 and parsed.dropna().nunique() >= 2:
        first = parsed.dropna().iloc[0]
        return (parsed - first).dt.total_seconds()
    return None


def detect_elapsed_seconds(df: pd.DataFrame, fallback_interval_s: float = 1.0) -> tuple[np.ndarray, str, float]:
    """Detect elapsed time from runtime/timestamp/Date+Time; use a user-set interval if absent."""
    # Prefer an actual per-row runtime if it changes. Some exports contain a constant job total.
    for col in ("job_runtime_sec", "elapsed_s", "elapsed_seconds", "runtime_sec"):
        if col in df.columns:
            vals = _numeric(df[col])
            if vals.notna().sum() >= 2 and vals.dropna().nunique() >= 2:
                vals = vals.astype(float)
                vals -= vals.dropna().iloc[0]
                diffs = vals.diff().abs().replace(0, np.nan).dropna()
                return vals.to_numpy(dtype=float), str(col), float(diffs.median()) if not diffs.empty else fallback_interval_s

    for col in ("timestamp", "time_stamp", "datetime", "date_time"):
        if col in df.columns:
            vals = _numeric_time(df[col])
            if vals is not None:
                diff = vals.diff().abs().replace(0, np.nan).dropna()
                return vals.to_numpy(dtype=float), str(col), float(diff.median()) if not diff.empty else fallback_interval_s

    if {"Date", "Time"}.issubset(df.columns):
        stamps = pd.to_datetime(
            df["Date"].astype("string").str.strip() + " " + df["Time"].astype("string").str.strip(),
            dayfirst=True, errors="coerce", utc=True,
        )
        if stamps.notna().sum() >= 2:
            first = stamps.dropna().iloc[0]
            secs = (stamps - first).dt.total_seconds()
            diff = secs.diff().abs().replace(0, np.nan).dropna()
            return secs.to_numpy(dtype=float), "Date + Time", float(diff.median()) if not diff.empty else fallback_interval_s

    if not math.isfinite(float(fallback_interval_s)) or float(fallback_interval_s) <= 0:
        raise DataFileError("Sampling interval must be greater than zero seconds.")
    secs = np.arange(len(df), dtype=float) * float(fallback_interval_s)
    return secs, "row order (manual interval)", float(fallback_interval_s)


@dataclass
class PreparedJob:
    rows: list[dict[str, float]]
    duration_s: int
    original_rows: int
    source_interval_s: float
    time_source: str
    dropped_rows: int
    filled_seconds: int
    mapping: dict[str, str]
    power_min_w: float
    power_max_w: float


def prepare_job(df: pd.DataFrame, mapping: dict[str, str | None], fallback_interval_s: float = 1.0) -> PreparedJob:
    missing = [key for key in S.FEATURE_KEYS if not mapping.get(key) or mapping[key] not in df.columns]
    if missing:
        labels = [label for key, label, _ in S.FEATURES if key in missing]
        raise DataFileError("Map all seven model inputs. Missing: " + ", ".join(labels))

    seconds, time_source, source_interval = detect_elapsed_seconds(df, fallback_interval_s)
    numeric = pd.DataFrame({key: _numeric(df[mapping[key]]) for key in S.FEATURE_KEYS})
    numeric["_elapsed_s"] = pd.to_numeric(pd.Series(seconds, index=df.index), errors="coerce")
    valid = numeric["_elapsed_s"].notna() & numeric[S.FEATURE_KEYS].notna().any(axis=1)
    dropped = int((~valid).sum())
    numeric = numeric.loc[valid].copy()
    if numeric.empty:
        raise DataFileError("No usable telemetry rows were found after reading the selected columns.")

    for key in S.FEATURE_KEYS:
        if numeric[key].notna().sum() == 0:
            label = next(label for k, label, _ in S.FEATURES if k == key)
            raise DataFileError(f"The selected column for {label} contains no numeric readings.")

    numeric = numeric.sort_values("_elapsed_s")
    numeric["_elapsed_s"] = numeric["_elapsed_s"] - float(numeric["_elapsed_s"].iloc[0])
    # Fill only short missing gaps in source rows; do not replace missing columns with zeros.
    numeric[S.FEATURE_KEYS] = numeric[S.FEATURE_KEYS].interpolate(limit=5, limit_direction="both")
    numeric[S.FEATURE_KEYS] = numeric[S.FEATURE_KEYS].ffill().bfill()
    if numeric[S.FEATURE_KEYS].isna().any().any():
        raise DataFileError("One or more required model features have no valid values. Check the CSV mapping.")

    if (numeric["power_draw_w"] < 0).any() or (numeric[["mem_used_mib", "mem_free_mib"]] < 0).any().any():
        raise DataFileError("Power and memory values must not be negative.")
    for key in ("util_gpu_pct", "util_mem_pct"):
        if ((numeric[key] < 0) | (numeric[key] > 100)).any():
            raise DataFileError(f"{key} contains values outside 0–100%.")
    if ((numeric["temp_gpu_c"] < -20) | (numeric["temp_gpu_c"] > 125)).any():
        raise DataFileError("GPU temperature contains values outside -20–125 °C.")
    if ((numeric["temp_mem_c"] < -20) | (numeric["temp_mem_c"] > 150)).any():
        raise DataFileError("GPU memory temperature contains values outside -20–150 °C.")

    # Aggregate all high-rate telemetry samples into one-second means. For a slower
    # logger, interpolate onto one-second ticks so the ESP32 receives a steady 1 Hz stream.
    numeric["_second"] = np.floor(numeric["_elapsed_s"].to_numpy(dtype=float) + 1e-9).astype(int)
    grouped = numeric.groupby("_second", sort=True)[S.FEATURE_KEYS].mean()
    last_second = int(grouped.index.max())
    full_index = pd.RangeIndex(0, last_second + 1, name="_second")
    before = len(grouped)
    grouped = grouped.reindex(full_index)
    missing_seconds = int(grouped.isna().all(axis=1).sum())
    grouped = grouped.interpolate(method="linear", limit_direction="both").ffill().bfill()
    if grouped.isna().any().any():
        raise DataFileError("Could not prepare complete one-second telemetry windows.")

    rows = []
    for second, values in grouped.iterrows():
        row = {key: float(values[key]) for key in S.FEATURE_KEYS}
        row["elapsed_s"] = float(second)
        rows.append(row)

    pvals = [r["power_draw_w"] for r in rows]
    clean_mapping = {key: str(mapping[key]) for key in S.FEATURE_KEYS}
    return PreparedJob(
        rows=rows,
        duration_s=int(len(rows)),  # Each row represents one complete one-second replay bin.
        original_rows=int(len(df)),
        source_interval_s=float(source_interval) if source_interval and math.isfinite(source_interval) else float(fallback_interval_s),
        time_source=time_source,
        dropped_rows=dropped,
        filled_seconds=missing_seconds,
        mapping=clean_mapping,
        power_min_w=float(min(pvals)),
        power_max_w=float(max(pvals)),
    )
