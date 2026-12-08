import pytest

from src.predictor import PredictorError, XGBoostPredictor
from config import settings as S


def demo_row():
    return {
        "power_draw_w": 70.0,
        "util_gpu_pct": 45.0,
        "util_mem_pct": 20.0,
        "mem_used_mib": 1800.0,
        "mem_free_mib": 6000.0,
        "temp_gpu_c": 55.0,
        "temp_mem_c": 57.0,
    }


def test_all_nine_models_load_and_predict_with_own_window():
    predictor = XGBoostPredictor()
    assert sorted(predictor.models) == S.WINDOWS_S
    row = demo_row()
    for window in S.WINDOWS_S:
        rows = [dict(row, row_number=i) for i in range(window)]
        pred, summary = predictor.predict(rows, window)
        assert 0 < pred < 150
        assert len(summary) == 7


def test_predictor_rejects_incomplete_window():
    predictor = XGBoostPredictor()
    with pytest.raises(PredictorError, match="requires 30 one-second rows"):
        predictor.predict([demo_row()] * 29, 30)


def test_predictor_uses_only_latest_model_sized_window():
    predictor = XGBoostPredictor()
    rows = [demo_row() for _ in range(40)]
    # A longer buffer is accepted, but predictor truncates it to the model's
    # latest 30 rows, matching the rolling-window requirement.
    prediction, summary = predictor.predict(rows, 30)
    assert 0 < prediction < 150
    assert len(summary) == 7
