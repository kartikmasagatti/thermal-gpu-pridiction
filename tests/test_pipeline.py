import pandas as pd
import pytest
from src.data_pipeline import auto_map_columns, prepare_job, DataFileError
from src.power_mapping import heater_command_from_gpu_power
from config import settings as S


def demo_frame():
    return pd.DataFrame({
        "timestamp": [1700000000.0, 1700000000.1, 1700000000.2, 1700000001.0],
        "power_draw_W": [20.0, 30.0, 40.0, 50.0],
        "utilization_gpu_pct": [10, 20, 30, 40],
        "utilization_memory_pct": [5, 6, 7, 8],
        "memory_used_MiB": [100, 110, 120, 130],
        "memory_free_MiB": [900, 890, 880, 870],
        "temperature_gpu": [35, 36, 37, 38],
        "temperature_memory": [37, 38, 39, 40],
    })


def test_auto_maps_seven_nvidia_features():
    df = demo_frame()
    mapping = auto_map_columns(df.columns)
    assert all(mapping[k] for k in S.FEATURE_KEYS)
    assert mapping["power_draw_w"] == "power_draw_W"
    assert mapping["temp_mem_c"] == "temperature_memory"


def test_prepare_job_aggregates_to_one_second():
    df = demo_frame()
    job = prepare_job(df, auto_map_columns(df.columns))
    assert len(job.rows) == 2
    # Two one-second bins (0 and 1) represent a two-second replay duration.
    assert job.duration_s == 2
    assert job.rows[0]["power_draw_w"] == pytest.approx(30.0)
    assert job.rows[1]["power_draw_w"] == pytest.approx(50.0)
    assert job.rows[0]["temp_gpu_c"] == pytest.approx(36.0)
    assert job.rows[1]["temp_gpu_c"] == pytest.approx(38.0)
    assert job.source_interval_s == pytest.approx(0.1, abs=0.01)


def test_missing_required_model_feature_is_rejected():
    df = demo_frame().drop(columns=["temperature_memory"])
    with pytest.raises(DataFileError, match="GPU memory temperature"):
        prepare_job(df, auto_map_columns(df.columns))


def test_power_mapping_scales_min_to_zero_and_caps_max_at_60_percent():
    low = heater_command_from_gpu_power(20, 20, 50)
    high = heater_command_from_gpu_power(50, 20, 50)
    assert low["heater_pwm_pct"] == 0
    assert low["heater_target_w"] == 0
    assert high["heater_pwm_pct"] == 60
    assert high["heater_target_w"] == pytest.approx(5.76)


def test_power_mapping_clamps_out_of_range_values_to_safe_cap():
    result = heater_command_from_gpu_power(100, 20, 50)
    assert result["heater_pwm_pct"] == 60
    assert result["heater_target_w"] == pytest.approx(5.76)


def test_power_mapping_rejects_negative_gpu_power():
    with pytest.raises(ValueError, match="cannot be negative"):
        heater_command_from_gpu_power(-1, 0, 50)


def test_flat_power_trace_is_safe_zero_heater_command():
    result = heater_command_from_gpu_power(40, 40, 40)
    assert result["heater_pwm_pct"] == 0
