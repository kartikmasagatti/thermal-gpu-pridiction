"""Real XGBoost predictor for the nine trained early-window models.

The supplied model files expect seven aggregate features created from their
respective early observation windows. This runtime computes the arithmetic
mean over an exact-length window of the latest one-second replay rows. Applying
the unchanged early-window-trained models to later rolling windows is an
experimental adaptation and must be validated with held-out jobs.
"""
from pathlib import Path
import time
import numpy as np
import pandas as pd
import xgboost as xgb

from config import settings as S

MODEL_FEATURES = [
    "early_power_draw_W",
    "early_utilization_gpu_pct",
    "early_utilization_memory_pct",
    "early_memory_used_MiB",
    "early_memory_free_MiB",
    "early_temperature_gpu",
    "early_temperature_memory",
]
RUNTIME_TO_MODEL = {
    "power_draw_w": "early_power_draw_W",
    "util_gpu_pct": "early_utilization_gpu_pct",
    "util_mem_pct": "early_utilization_memory_pct",
    "mem_used_mib": "early_memory_used_MiB",
    "mem_free_mib": "early_memory_free_MiB",
    "temp_gpu_c": "early_temperature_gpu",
    "temp_mem_c": "early_temperature_memory",
}

class PredictorError(RuntimeError):
    pass

class XGBoostPredictor:
    name = "Trained XGBoost (MIT SuperCloud models)"
    is_real_model = True

    def __init__(self, model_root=None):
        self.model_root = Path(model_root or Path(__file__).resolve().parents[1] / "models")
        self.models = {}
        missing = []
        for window in S.WINDOWS_S:
            path = self.model_root / f"{window}s" / "XGBOOST" / f"model_a_{window}s_xgboost.json"
            if not path.is_file():
                missing.append(str(path))
                continue
            booster = xgb.Booster()
            try:
                booster.load_model(str(path))
            except Exception as exc:
                raise PredictorError(f"Could not load {window}s model: {exc}") from exc
            names = booster.feature_names
            if names and names != MODEL_FEATURES:
                raise PredictorError(f"{window}s model feature order mismatch: {names}")
            if booster.num_features() != len(MODEL_FEATURES):
                raise PredictorError(f"{window}s model expects {booster.num_features()} features, expected 7.")
            self.models[window] = booster
        if missing:
            raise PredictorError("Missing trained model files:\n" + "\n".join(missing))
        if len(self.models) != len(S.WINDOWS_S):
            raise PredictorError("Not all nine observation-window models loaded.")

    def predict(self, buffer: list, window_s: float):
        window = int(window_s)
        if window not in self.models:
            raise PredictorError(f"No trained model for {window_s} seconds.")
        if len(buffer) < window:
            raise PredictorError(
                f"The {window}s model requires {window} one-second rows; received {len(buffer)}."
            )
        # Enforce each model's own latest-N lookback even if a caller passes a
        # longer replay buffer by mistake.
        buffer = list(buffer[-window:])
        summary = {}
        for runtime_key, model_key in RUNTIME_TO_MODEL.items():
            vals = np.asarray([r.get(runtime_key, np.nan) for r in buffer], dtype=float)
            vals = vals[np.isfinite(vals)]
            if vals.size == 0:
                raise PredictorError(f"No valid values for {runtime_key}.")
            summary[model_key] = float(np.mean(vals))
        row = [summary[name] for name in MODEL_FEATURES]
        if not np.isfinite(row).all():
            raise PredictorError("Non-finite feature value found.")
        dm = xgb.DMatrix(np.asarray([row], dtype=np.float32), feature_names=MODEL_FEATURES)
        started = time.perf_counter()
        prediction = float(self.models[window].predict(dm)[0])
        self.last_inference_ms = (time.perf_counter() - started) * 1000.0
        return prediction, summary
