from pathlib import Path

from config import settings as S

ROOT = Path(__file__).resolve().parents[1]


def test_both_firmware_copies_are_identical():
    root_sketch = (ROOT / "ECO_DC_ESP32.ino").read_bytes()
    deploy_sketch = (ROOT / "firmware" / "esp32" / "ECO_DC_ESP32.ino").read_bytes()
    assert root_sketch == deploy_sketch


def test_firmware_limits_match_dashboard_configuration():
    source = (ROOT / "ECO_DC_ESP32.ino").read_text(encoding="utf-8")
    assert f"RIG_SOFTWARE_CUTOFF_C = {S.RIG_SOFTWARE_CUTOFF_C:.1f}f" in source
    assert f"HEATER_MAX_PWM_PCT = {S.HEATER_MAX_PWM_PCT:.1f}f" in source
    assert "overTempLatched = true" in source
    assert "validSensorStreak >= 2" in source
    assert "fabsf(value - 85.0f) < 0.01f" in source
    assert "HELLO_PERIOD_MS = 2000" in source
    assert "FAN_TACH_FAILSAFE" in source
    assert "HOST_TIMEOUT_FAILSAFE" in source
    assert f'doc["protocol"] = {S.FIRMWARE_PROTOCOL};' in source


def test_dashboard_and_firmware_keep_heater_cap_below_full_duty():
    source = (ROOT / "ECO_DC_ESP32.ino").read_text(encoding="utf-8")
    assert S.HEATER_MAX_PWM_PCT == 60.0
    assert "heaterPct > HEATER_MAX_PWM_PCT" in source
    assert S.HEATER_MAX_SAFE_POWER_W == 5.76


def test_startup_sensor_grace_does_not_latch_before_first_valid_samples():
    source = (ROOT / "ECO_DC_ESP32.ino").read_text(encoding="utf-8")
    assert "SENSOR_STARTUP_GRACE_MS = 5000" in source
    assert "bool sensorEverHealthy = false;" in source
    assert 'safetyState = "SENSOR_STARTUP"' in source
    assert "if (!sensorEverHealthy && (now - bootMs < SENSOR_STARTUP_GRACE_MS))" in source


def test_fan_idle_defaults_to_minimum_request_and_uses_separate_ledc_timer():
    source = (ROOT / "ECO_DC_ESP32.ino").read_text(encoding="utf-8")
    assert "FAN_PWM_FREQ_HZ = 25000" in source
    assert "HEATER_PWM_CHANNEL = 0" in source
    assert "FAN_PWM_CHANNEL = 8" in source
    assert "ledcAttachChannel(pin, frequency, bits, channel)" in source
    assert "FAN_PWM_CHANNEL = 8" in source  # ESP32 group 1 vs heater group 0
    assert "float fanAppliedPct = 0.0f" in source
    assert "float fanGpioHighPct = 100.0f" in source
    assert "setFan(0.0f);" in source
    assert "setFan((thermalControlStarted || overTempLatched) ? 100.0f : 0.0f);" in source
    assert 'safetyState = "WAITING_FOR_PREDICTION"' in source
    assert 'latchFault("FAN_TACH_FAILSAFE"' in source
    assert 'doc["fan_demand_active"] = fanDemandActive;' in source


def test_firmware_protocol_v7_reports_last_accepted_sequence():
    source = (ROOT / "ECO_DC_ESP32.ino").read_text(encoding="utf-8")
    assert S.FIRMWARE_PROTOCOL == 7
    assert 'doc["protocol"] = 7;' in source
    assert 'doc["last_seq"] = lastAcceptedSeq;' in source


def test_fan_cooling_tier_thresholds_and_pwm_match_original_pc_configuration():
    source = (ROOT / "ECO_DC_ESP32.ino").read_text(encoding="utf-8")
    low, medium, high = S.TIER_BOUNDS_C
    assert f"TIER_LOW_C = {low:.1f}f" in source
    assert f"TIER_MEDIUM_C = {medium:.1f}f" in source
    assert f"TIER_HIGH_C = {high:.1f}f" in source
    assert f"PWM_LOW = {S.PWM_BY_TIER['Low']:.1f}f" in source
    assert f"PWM_MEDIUM = {S.PWM_BY_TIER['Medium']:.1f}f" in source
    assert f"PWM_HIGH = {S.PWM_BY_TIER['High']:.1f}f" in source
    assert f"PWM_CRITICAL = {S.PWM_BY_TIER['Critical']:.1f}f" in source


def test_firmware_includes_string_compare_declaration_for_tier_logic():
    source = (ROOT / "ECO_DC_ESP32.ino").read_text(encoding="utf-8")
    assert "#include <string.h>" in source
    assert 'strcmp(tier, "Low")' in source
    assert 'return PWM_CRITICAL;' in source


def test_dashboard_does_not_require_tach_pulses_while_fan_is_idle():
    source = (ROOT / "app.py").read_text(encoding="utf-8")
    assert 'and telem.get("sensor_ok")' in source
    assert 'and not telem.get("requires_rearm", False)' in source
    assert '"IDLE · NO PULSES EXPECTED"' in source
    assert 'or not bool(prior_telem.get("fan_ok"))' not in source
    assert 'or not bool(telem.get("fan_ok"))' not in source


def test_firmware_waits_for_prediction_and_fan_tach_before_heater():
    source = (ROOT / "ECO_DC_ESP32.ino").read_text(encoding="utf-8")
    waiting = source[source.index('if (!predictionValid || latestPredictionMode == "prediction_stale_failsafe"') :source.index('const char* nextTier = tierForPrediction')]
    assert 'setHeater(0.0f);' in waiting
    assert 'setFan(0.0f);' in waiting
    fan_gate = source[source.index('// Do not energize the heater until'):source.index('setHeater(requestedHeaterPct);')]
    assert 'if (!fanOk)' in fan_gate
    assert 'latchFault("FAN_TACH_FAILSAFE"' in fan_gate


def test_missing_prediction_keeps_simulated_heater_off_and_fan_idle_without_latching_fault():
    source = (ROOT / "ECO_DC_ESP32.ino").read_text(encoding="utf-8")
    waiting = source[source.index('if (!predictionValid || latestPredictionMode == "prediction_stale_failsafe"') :source.index('const char* nextTier = tierForPrediction')]
    assert 'setHeater(0.0f);' in waiting
    assert 'setFan(0.0f);' in waiting
    assert 'latchFault("PREDICTION_STALE_FAILSAFE"' not in source


def test_ds18b20_transient_invalid_readings_retry_before_fault():
    source = (ROOT / "ECO_DC_ESP32.ino").read_text(encoding="utf-8")
    assert "SENSOR_FAILURE_STREAK_LIMIT = 5" in source
    assert "SENSOR_STALE_MS = 2500" in source
    assert "bool sensorReadDegraded = false;" in source
    assert "invalidSensorStreak >= SENSOR_FAILURE_STREAK_LIMIT" in source
    assert "Transient DS18B20 read error" in source


def test_sensor_telemetry_is_faster_and_reports_sample_health():
    source = (ROOT / "ECO_DC_ESP32.ino").read_text(encoding="utf-8")
    assert "TELEMETRY_PERIOD_MS = 100" in source
    assert "SENSOR_REQUEST_PERIOD_MS = 125" in source
    assert "SENSOR_CONVERSION_MS = 100" in source
    assert "ds18b20.setResolution(9)" in source
    assert '@st.fragment(run_every=0.25)' in (ROOT / "app.py").read_text(encoding="utf-8")
    assert 'doc["sensor_degraded"] = sensorReadDegraded;' in source
    assert 'doc["sensor_sample_age_ms"]' in source
    assert 'doc["host_command_age_ms"]' in source


def test_dashboard_does_not_default_missing_fan_pwm_telemetry_to_100_percent():
    source = (ROOT / "app.py").read_text(encoding="utf-8")
    assert "telem.get('fan_pwm_applied_pct', 100)" not in source
    assert "telem_now.get('fan_pwm_applied_pct', 100)" not in source
    assert 'else "—"' in source


def test_firmware_reports_pwm_initialization_per_output():
    source = (ROOT / "ECO_DC_ESP32.ino").read_text(encoding="utf-8")
    assert 'doc["heater_pwm_ready"] = heaterPwmReady;' in source
    assert 'doc["fan_pwm_ready"] = fanPwmReady;' in source
    assert 'doc["pwm_init_ok"] = pwmInitOk;' in source


def test_dashboard_does_not_disarm_on_a_short_telemetry_gap():
    source = (ROOT / "app.py").read_text(encoding="utf-8")
    assert 'telemetry_degraded = bool(link.connected and link.ready and prior_telem is None)' in source
    assert '0.0 if (telemetry_degraded or sensor_degraded)' in source
    stale_branch = source[source.index('telemetry_degraded = bool') : source.index('sent_cmd = None')]
    assert 'if prior_telem is None' not in stale_branch
    confirmed_fault_branch = source[source.index('if link.connected and link.ready and prior_telem is not None:') : source.index('sent_cmd = None')]
    assert 'stop_device_locally()' in confirmed_fault_branch


def test_dashboard_preloads_xgboost_models_before_replay():
    source = (ROOT / "app.py").read_text(encoding="utf-8")
    prepare = source[source.index('if st.button("Prepare one-second replay"') : source.index('# ------------------------- 3. Replay')]
    assert 'load_predictor()' in prepare
    assert 'loading all nine XGBoost models' in prepare


def test_fault_before_first_prediction_does_not_force_full_fan():
    source = (ROOT / "ECO_DC_ESP32.ino").read_text(encoding="utf-8")
    block = source[source.index("void forceSafeOutputs()") : source.index("void latchFault")]
    assert 'setFan((thermalControlStarted || overTempLatched) ? 100.0f : 0.0f);' in block
    assert "bool thermalControlStarted = false;" in source


def test_tachometer_interrupt_has_noise_filter():
    source = (ROOT / "ECO_DC_ESP32.ino").read_text(encoding="utf-8")
    assert "TACH_DEBOUNCE_US = 1500" in source
    isr = source[source.index("void IRAM_ATTR onFanTachPulse()") : source.index("bool attachPwmOutput")]
    assert "micros()" in isr and "TACH_DEBOUNCE_US" in isr


def test_safe_explicit_disarm_clears_recoverable_fan_tach_latch():
    source = (ROOT / "ECO_DC_ESP32.ino").read_text(encoding="utf-8")
    disarm = source[source.index("if (!armRequest) {") : source.index("} else {", source.index("if (!armRequest) {"))]
    assert "!overTempLatched" in disarm
    assert "sensorOk" in disarm
    assert "sensorTempC < RIG_SOFTWARE_CUTOFF_C" in disarm
    assert "pwmInitOk" in disarm
    assert "requiresRearm = false;" in disarm
    assert "thermalControlStarted = false;" in disarm
    assert "fanOk" not in disarm  # disarm is not a declaration that the fan is healthy

    app_source = (ROOT / "app.py").read_text(encoding="utf-8")
    assert "can_clear_recovered_fault_policy(" in app_source
    assert "DISARMED · SAFETY LOCK" in app_source


def test_fan_tach_is_still_required_before_heater_after_rearm():
    source = (ROOT / "ECO_DC_ESP32.ino").read_text(encoding="utf-8")
    fan_gate = source[source.index("// Do not energize the heater until") : source.index("setHeater(requestedHeaterPct);")]
    assert "if (!fanOk)" in fan_gate
    assert 'latchFault("FAN_TACH_FAILSAFE"' in fan_gate


def test_arm_button_requires_pwm_initialization():
    source = (ROOT / "app.py").read_text(encoding="utf-8")
    assert 'and telem.get("pwm_init_ok") is True' in source


def test_bc547_fan_pwm_is_inverted_at_gpio19():
    source = (ROOT / "ECO_DC_ESP32.ino").read_text(encoding="utf-8")
    assert "fanGpioHighPct = 100.0f - requestedSignalHighPct;" in source
    assert "writePwmOutput(FAN_TRANSISTOR_PIN, FAN_PWM_CHANNEL, FAN_PWM_BITS, fanGpioHighPct);" in source


def test_thermal_session_starts_only_on_armed_usable_prediction():
    source = (ROOT / "ECO_DC_ESP32.ino").read_text(encoding="utf-8")
    block = source[source.index("const String incomingMode") : source.index("latestGpuPowerW = gpuPower;")]
    assert "if (predictionIsValid && usablePredictionMode)" in block
    assert "thermalControlStarted = true;" in block
    assert "if (!armRequest)" in source
