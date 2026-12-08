from src.safety_policy import can_clear_recovered_fault


def telemetry(**overrides):
    base = {
        "requires_rearm": True,
        "sensor_ok": True,
        "sensor_temp_c": 25.0,
        "pwm_init_ok": True,
        "safety_state": "REARM_REQUIRED",
        "thermal_control_started": True,
        "fan_demand_active": True,
        "fan_ok": False,
        "fan_rpm": 0,
    }
    base.update(overrides)
    return base


def can_clear(data):
    return can_clear_recovered_fault(
        data,
        link_connected=True,
        link_ready=True,
        sequence_synced=True,
        cutoff_c=45.0,
    )


def test_fan_tach_fail_safe_can_be_explicitly_disarmed_when_sensor_and_pwm_are_safe():
    # This reproduces the screenshot: healthy DS18B20 at 25 C, zero fan RPM,
    # safety latch active. Disarm may be sent; this does not certify the fan.
    assert can_clear(telemetry()) is True


def test_recovery_disarm_is_blocked_when_sensor_is_not_healthy():
    assert can_clear(telemetry(sensor_ok=False)) is False


def test_recovery_disarm_is_blocked_at_or_above_temperature_cutoff():
    assert can_clear(telemetry(sensor_temp_c=45.0)) is False
    assert can_clear(telemetry(sensor_temp_c=52.0)) is False


def test_recovery_disarm_is_blocked_for_overtemperature_lockout():
    assert can_clear(telemetry(safety_state="RIG_OVER_TEMP_LOCKOUT")) is False


def test_recovery_disarm_is_blocked_when_pwm_initialization_failed():
    assert can_clear(telemetry(pwm_init_ok=False, safety_state="PWM_INIT_FAILSAFE")) is False


def test_recovery_disarm_requires_a_current_rearm_latch():
    assert can_clear(telemetry(requires_rearm=False)) is False


def test_recovery_disarm_requires_valid_finite_temperature():
    assert can_clear(telemetry(sensor_temp_c=None)) is False
    assert can_clear(telemetry(sensor_temp_c=float("nan"))) is False


def test_recovery_disarm_requires_healthy_synchronized_serial_link():
    data = telemetry()
    assert can_clear_recovered_fault(data, link_connected=False, link_ready=True, sequence_synced=True, cutoff_c=45.0) is False
    assert can_clear_recovered_fault(data, link_connected=True, link_ready=False, sequence_synced=True, cutoff_c=45.0) is False
    assert can_clear_recovered_fault(data, link_connected=True, link_ready=True, sequence_synced=False, cutoff_c=45.0) is False


def test_missing_telemetry_cannot_clear_a_fault():
    assert can_clear(None) is False
