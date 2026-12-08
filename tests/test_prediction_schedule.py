import pytest

from src.prediction_schedule import active_model_due, latest_window, model_to_run_at, select_active_window
from config import settings as S


def test_model_takes_over_only_at_its_own_threshold():
    assert select_active_window(9, S.WINDOWS_S) is None
    assert select_active_window(10, S.WINDOWS_S) == 10
    assert select_active_window(29, S.WINDOWS_S) == 10
    assert select_active_window(30, S.WINDOWS_S) == 30
    assert select_active_window(59, S.WINDOWS_S) == 30
    assert select_active_window(60, S.WINDOWS_S) == 60
    assert select_active_window(119, S.WINDOWS_S) == 60
    assert select_active_window(120, S.WINDOWS_S) == 120
    assert select_active_window(600, S.WINDOWS_S) == 600


def test_only_the_active_model_runs_every_ten_seconds():
    expected = {
        10: 10, 20: 10,
        30: 30, 40: 30, 50: 30,
        60: 60, 70: 60, 80: 60, 90: 60, 100: 60, 110: 60,
        120: 120,
    }
    for second, expected_window in expected.items():
        active = select_active_window(second, S.WINDOWS_S)
        assert active == expected_window
        assert model_to_run_at(second, S.WINDOWS_S, interval_s=10) == expected_window

    assert model_to_run_at(39, S.WINDOWS_S, interval_s=10) is None
    assert model_to_run_at(59, S.WINDOWS_S, interval_s=10) is None


def test_shorter_model_stops_when_longer_model_takes_over():
    # At t=60, only the 60s model is due; 10s and 30s are not called.
    active = select_active_window(60, S.WINDOWS_S)
    assert active == 60
    assert active_model_due(60, active, interval_s=10)
    assert model_to_run_at(60, S.WINDOWS_S, interval_s=10) == 60
    assert model_to_run_at(70, S.WINDOWS_S, interval_s=10) == 60


def test_each_model_receives_its_own_latest_complete_window():
    rows = [{"second": i} for i in range(1, 81)]
    # 30s model at t=40: latest 30 rows are 11..40.
    selected_30 = latest_window(rows[:40], 30)
    assert len(selected_30) == 30
    assert selected_30[0]["second"] == 11
    assert selected_30[-1]["second"] == 40
    # 60s model at t=70: latest 60 rows are 11..70.
    selected_60 = latest_window(rows[:70], 60)
    assert len(selected_60) == 60
    assert selected_60[0]["second"] == 11
    assert selected_60[-1]["second"] == 70
    # 600s model at t=610: latest 600 rows are 11..610.
    long_rows = [{"second": i} for i in range(1, 611)]
    selected_600 = latest_window(long_rows, 600)
    assert selected_600[0]["second"] == 11
    assert selected_600[-1]["second"] == 610


def test_twenty_minute_replay_has_one_exclusive_prediction_every_ten_seconds():
    events = []
    for second in range(1, 1201):
        model = model_to_run_at(second, S.WINDOWS_S, interval_s=10)
        if model is not None:
            events.append((second, model))

    assert len(events) == 120
    assert events[0] == (10, 10)
    assert events[1] == (20, 10)
    assert events[2] == (30, 30)
    assert events[3] == (40, 30)
    assert events[5] == (60, 60)
    assert events[-1] == (1200, 600)
    # Exactly one model is scheduled per event, and the selected window changes
    # only at 30, 60, 120, 180, 240, 300, 360 and 600 seconds.
    transitions = [(t, w) for t, w in events if t == w]
    assert transitions == [(w, w) for w in S.WINDOWS_S]


def test_invalid_schedule_inputs_are_rejected():
    with pytest.raises(ValueError):
        active_model_due(20, 10, interval_s=0)
    with pytest.raises(ValueError):
        latest_window([], 0)
    with pytest.raises(ValueError):
        select_active_window(20, [10, 0, 30])
