/*
  ECO-DC physical prototype - PC/ESP32 protocol v7

  Hardware profile (ESP32-WROOM-32 DevKit):
    DS18B20 DATA       -> GPIO 4, 4.7k pull-up to 3.3V
    AO3400A MOSFET GATE -> GPIO 18 through 100 ohm; 10k gate-to-GND pulldown
    Fan PWM transistor -> GPIO 19 through 1k to BC547B base
    BC547B emitter     -> common GND; collector -> fan BLUE PWM wire
    Fan tach YELLOW    -> GPIO 34, external 10k pull-up to 3.3V
    Fan RED            -> fused +12V; fan BLACK -> common GND

  The BC547B is an open-collector inverter for the 4-wire fan PWM input.
  GPIO19 HIGH turns the transistor ON (fan PWM line LOW). GPIO19 LOW releases
  the fan PWM line, allowing the fan's internal pull-up to request full speed.

  PC sends a foreground command during each replay step. Its background worker
  repeats the complete type:"command" packet with a fresh sequence number every
  750 ms while the foreground app refreshes its 10-second lease. After 2.5 s
  without a fresh foreground command, that heartbeat sets heater PWM to 0%.
  The ESP32 host watchdog is 3 seconds after the last accepted command. The ESP32
  returns a protocol hello every 2 seconds and telemetry every 100 ms. The fan is
  held at 0% (minimum/stop request) before the first valid prediction; faults
  and PC watchdog timeouts request full fan speed while forcing the heater OFF.

  IMPORTANT: software is not a substitute for a correctly rated DC fuse, an
  independent normally-closed thermal cutoff in series with the heater, a
  manual power disconnect, and secure resistor/heatsink mounting. Never run
  the heater until those protections and the component pinouts are verified.
*/

#include <Arduino.h>
#include <math.h>
#include <string.h>
#if __has_include(<esp_arduino_version.h>)
  #include <esp_arduino_version.h>
#endif
#include <OneWire.h>
#include <DallasTemperature.h>
#include <ArduinoJson.h>

// --------------------------- Hardware pins ---------------------------
static const uint8_t DS18B20_PIN = 4;
static const uint8_t HEATER_MOSFET_PIN = 18;
static const uint8_t FAN_TRANSISTOR_PIN = 19;
static const uint8_t FAN_TACH_PIN = 34;

// --------------------------- Protocol/timing --------------------------
static const uint32_t SERIAL_BAUD = 115200;
static const uint32_t HOST_WATCHDOG_MS = 3000;
static const uint32_t HELLO_PERIOD_MS = 2000;
static const uint32_t TELEMETRY_PERIOD_MS = 100;
static const uint32_t SENSOR_REQUEST_PERIOD_MS = 125; // nonblocking 8 Hz sampling
static const uint32_t SENSOR_CONVERSION_MS = 100; // DS18B20 at 9-bit resolution (~94 ms max)
static const uint32_t SENSOR_STALE_MS = 2500;
static const uint8_t SENSOR_FAILURE_STREAK_LIMIT = 5;
static const uint32_t SENSOR_STARTUP_GRACE_MS = 5000;
static const uint32_t FAN_TACH_TIMEOUT_MS = 2500;
static const uint32_t FAN_STARTUP_TIMEOUT_MS = 4000;
static const uint32_t RPM_SAMPLE_MS = 1000;
static const uint32_t TACH_DEBOUNCE_US = 1500; // reject EMI/noise; 4500 RPM, 2 PPR ~= 6.7 ms period

// --------------------------- PWM configuration -----------------------
static const uint32_t HEATER_PWM_FREQ_HZ = 1000;
static const uint8_t HEATER_PWM_BITS = 10;
static const uint8_t HEATER_PWM_CHANNEL = 0; // timer 0 on classic ESP32
static const uint32_t FAN_PWM_FREQ_HZ = 25000;
static const uint8_t FAN_PWM_BITS = 8;
static const uint8_t FAN_PWM_CHANNEL = 8; // separate LEDC group/timer pool from heater on ESP32-WROOM-32

// --------------------------- Safe prototype limits -------------------
static const float RIG_SOFTWARE_CUTOFF_C = 45.0f;
static const float HEATER_MAX_PWM_PCT = 60.0f;
static const float HEATER_MAX_POWER_W = 9.6f; // 12V^2 / 15 ohm, estimated at 100% duty
static const float MAX_VALID_RPM = 10000.0f;

// GPU-peak prediction -> fan signal duty. These are the supplied prototype
// control values; calibrate them on the actual fan before making performance claims.
static const float TIER_LOW_C = 35.0f;
static const float TIER_MEDIUM_C = 45.0f;
static const float TIER_HIGH_C = 71.0f;
static const float PWM_LOW = 30.0f;
static const float PWM_MEDIUM = 30.0f;
static const float PWM_HIGH = 47.8f;
static const float PWM_CRITICAL = 100.0f;

OneWire oneWire(DS18B20_PIN);
DallasTemperature ds18b20(&oneWire);

// --------------------------- Device/host state ------------------------
int32_t lastAckSeq = -1;
int32_t lastAcceptedSeq = -1;
float latestGpuPowerW = 0.0f;
float requestedHeaterPct = 0.0f;
float requestedPredictionC = NAN;
uint16_t latestPredictionWindowS = 0;
String latestPredictionMode = "none";
bool predictionValid = false;
bool hostArmedRequest = false;
bool hostCommandSeen = false;
uint32_t lastHostCommandMs = 0;

// --------------------------- DS18B20 state ----------------------------
float sensorTempC = NAN;
bool sensorOk = false;
bool sensorEverHealthy = false;
uint8_t validSensorStreak = 0;
bool sensorConversionPending = false;
bool sensorReadDegraded = false;
uint8_t invalidSensorStreak = 0;
uint32_t lastSensorRequestMs = 0;
uint32_t lastGoodSensorMs = 0;
bool overTempLatched = false;

// --------------------------- PWM and safety state --------------------
bool heaterPwmReady = false;
bool fanPwmReady = false;
bool pwmInitOk = false;
bool fanDemandActive = false;
bool fanHasPulseSinceDemand = false;
uint32_t fanDemandStartMs = 0;
bool requiresRearm = false;
bool thermalControlStarted = false; // true only after an armed, usable prediction starts a cooling tier
float heaterAppliedPct = 0.0f;
float fanAppliedPct = 0.0f;       // duty requested at the fan's blue PWM input
float fanGpioHighPct = 100.0f;      // duty on GPIO19 before transistor inversion
float heaterEstimatedPowerW = 0.0f;
String selectedTier = "WAITING";
String safetyState = "BOOT_IDLE";
String reasonText = "Boot: heater OFF; fan at minimum/stop request until prediction";
String lastCommandError = "";

// --------------------------- Fan tachometer ---------------------------
volatile uint32_t tachPulseCount = 0;
volatile uint32_t lastTachEdgeUs = 0;
uint32_t lastRpmSampleMs = 0;
uint32_t lastRpmPulseCount = 0;
uint32_t lastTachPulseMs = 0;
bool fanTachSeen = false;
bool fanOk = false;
float fanRpm = NAN;

// --------------------------- Scheduling -------------------------------
uint32_t bootMs = 0;
uint32_t lastTelemetryMs = 0;
uint32_t lastHelloMs = 0;
uint32_t lastNormalReasonUpdateMs = 0;
float lastReasonPredictionC = NAN;

void IRAM_ATTR onFanTachPulse() {
  const uint32_t edgeUs = micros();
  if ((uint32_t)(edgeUs - lastTachEdgeUs) >= TACH_DEBOUNCE_US) {
    tachPulseCount++;
    lastTachEdgeUs = edgeUs;
  }
}

bool attachPwmOutput(uint8_t pin, uint8_t channel, uint32_t frequency, uint8_t bits) {
#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
  // On ESP32-WROOM-32, channel 0 is group 0 and channel 8 is group 1;
  // they use separate LEDC timer pools for independent heater/fan frequencies.
  return ledcAttachChannel(pin, frequency, bits, channel);
#else
  if (ledcSetup(channel, frequency, bits) <= 0.0) return false;
  ledcAttachPin(pin, channel);
  return true;
#endif
}

void writePwmOutput(uint8_t pin, uint8_t channel, uint8_t bits, float percent) {
  percent = constrain(percent, 0.0f, 100.0f);
#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 4
  // Arduino-ESP32 4.x uses an inclusive full-on duty value (2^resolution).
  const uint32_t maxDuty = (1UL << bits);
#else
  const uint32_t maxDuty = (1UL << bits) - 1UL;
#endif
  const uint32_t duty = (uint32_t)lroundf((percent / 100.0f) * maxDuty);
#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
  (void)channel;
  ledcWrite(pin, duty);
#else
  ledcWrite(channel, duty);
#endif
}

void setHeater(float percent) {
  percent = constrain(percent, 0.0f, HEATER_MAX_PWM_PCT);
  heaterAppliedPct = percent;
  heaterEstimatedPowerW = HEATER_MAX_POWER_W * percent / 100.0f;
  if (heaterPwmReady) {
    writePwmOutput(HEATER_MOSFET_PIN, HEATER_PWM_CHANNEL, HEATER_PWM_BITS, percent);
  } else {
    digitalWrite(HEATER_MOSFET_PIN, LOW);
    heaterAppliedPct = 0.0f;
    heaterEstimatedPowerW = 0.0f;
  }
}

void setFan(float requestedSignalHighPct) {
  // requestedSignalHighPct is the HIGH-duty percentage measured at the fan's
  // BLUE control input. BC547B open-collector wiring inverts GPIO19.
  requestedSignalHighPct = constrain(requestedSignalHighPct, 0.0f, 100.0f);
  const bool nextDemandActive = requestedSignalHighPct > 0.01f;
  const uint32_t now = millis();

  if (nextDemandActive && !fanDemandActive) {
    fanDemandStartMs = now;
    fanHasPulseSinceDemand = false;
    fanOk = false;
    fanRpm = 0.0f;
    lastTachPulseMs = 0;
    noInterrupts();
    lastRpmPulseCount = tachPulseCount;
    interrupts();
    lastRpmSampleMs = now;
  } else if (!nextDemandActive && fanDemandActive) {
    fanHasPulseSinceDemand = false;
    fanOk = false;
    fanRpm = 0.0f;
    noInterrupts();
    lastRpmPulseCount = tachPulseCount;
    interrupts();
    lastRpmSampleMs = now;
  }

  fanDemandActive = nextDemandActive;
  fanAppliedPct = requestedSignalHighPct;
  fanGpioHighPct = 100.0f - requestedSignalHighPct;

  if (fanPwmReady) {
    writePwmOutput(FAN_TRANSISTOR_PIN, FAN_PWM_CHANNEL, FAN_PWM_BITS, fanGpioHighPct);
  } else if (requestedSignalHighPct <= 0.01f) {
    // PWM hardware unavailable but no cooling tier has been requested:
    // hold BC547B ON so the blue fan-control wire stays LOW (idle request).
    // The heater remains inhibited because pwmInitOk is false.
    digitalWrite(FAN_TRANSISTOR_PIN, HIGH);
    fanAppliedPct = 0.0f;
    fanGpioHighPct = 100.0f;
  } else {
    // A cooling tier is required but PWM generation failed: release the
    // open-collector line so the fan's internal pull-up requests full speed.
    digitalWrite(FAN_TRANSISTOR_PIN, LOW);
    fanAppliedPct = 100.0f;
    fanGpioHighPct = 0.0f;
    if (!fanDemandActive) {
      fanDemandActive = true;
      fanDemandStartMs = now;
      fanHasPulseSinceDemand = false;
      fanOk = false;
      lastTachPulseMs = 0;
    }
  }
}

void forceSafeOutputs() {
  hostArmedRequest = false;
  requestedHeaterPct = 0.0f;
  setHeater(0.0f);
  // Before any cooling tier has started there is no software-generated heat
  // load to remove, so keep the fan idle. Once thermal control has started,
  // faults request full fan. Overtemperature always requests full fan.
  setFan((thermalControlStarted || overTempLatched) ? 100.0f : 0.0f);
}

void latchFault(const char* state, const char* reason) {
  const bool newFault = !requiresRearm || safetyState != state;
  requiresRearm = true;
  forceSafeOutputs();
  if (newFault) {
    safetyState = state;
    reasonText = reason;
  }
}

const char* tierForPrediction(float tempC) {
  if (tempC < TIER_LOW_C) return "Low";
  if (tempC < TIER_MEDIUM_C) return "Medium";
  if (tempC < TIER_HIGH_C) return "High";
  return "Critical";
}

float pwmForTier(const char* tier) {
  if (strcmp(tier, "Low") == 0) return PWM_LOW;
  if (strcmp(tier, "Medium") == 0) return PWM_MEDIUM;
  if (strcmp(tier, "High") == 0) return PWM_HIGH;
  return PWM_CRITICAL;
}

bool validSensorValue(float value) {
  if (!isfinite(value)) return false;
  if (value == DEVICE_DISCONNECTED_C) return false;
  if (value < -55.0f || value > 125.0f) return false;
  // 85 C is the DS18B20 power-on register value; do not treat it as a sample.
  if (fabsf(value - 85.0f) < 0.01f) return false;
  return true;
}

void readTemperatureAsync() {
  const uint32_t now = millis();

  if (!sensorConversionPending && now - lastSensorRequestMs >= SENSOR_REQUEST_PERIOD_MS) {
    ds18b20.requestTemperatures();
    sensorConversionPending = true;
    lastSensorRequestMs = now;
  }

  if (sensorConversionPending && now - lastSensorRequestMs >= SENSOR_CONVERSION_MS) {
    const float value = ds18b20.getTempCByIndex(0);
    sensorConversionPending = false;

    if (validSensorValue(value)) {
      sensorTempC = value;
      lastGoodSensorMs = now;
      invalidSensorStreak = 0;
      sensorReadDegraded = false;
      if (validSensorStreak < 2) validSensorStreak++;
      sensorOk = (validSensorStreak >= 2);
      if (sensorOk) sensorEverHealthy = true;
      if (value >= RIG_SOFTWARE_CUTOFF_C) {
        overTempLatched = true;
      }
    } else {
      // A single DS18B20 bus glitch is a retry condition, not a permanent
      // system fault. Keep the last good value, turn the heater OFF, and
      // require several consecutive bad conversions before latching a fault.
      sensorReadDegraded = true;
      if (invalidSensorStreak < 255) invalidSensorStreak++;
      if (invalidSensorStreak >= SENSOR_FAILURE_STREAK_LIMIT) {
        sensorOk = false;
        validSensorStreak = 0;
      }
    }
  }

  if (sensorEverHealthy && lastGoodSensorMs > 0 &&
      now - lastGoodSensorMs > SENSOR_STALE_MS) {
    sensorOk = false;
    validSensorStreak = 0;
    sensorReadDegraded = true;
  }
}

void updateRpmAndFanHealth() {
  const uint32_t now = millis();
  if (!fanDemandActive) {
    fanOk = false;
    fanRpm = 0.0f;
  }

  if (now - lastRpmSampleMs < RPM_SAMPLE_MS) {
    fanOk = fanDemandActive && fanHasPulseSinceDemand &&
            lastTachPulseMs > 0 && (now - lastTachPulseMs <= FAN_TACH_TIMEOUT_MS);
    return;
  }

  noInterrupts();
  const uint32_t pulses = tachPulseCount;
  interrupts();

  const uint32_t delta = pulses - lastRpmPulseCount;
  const uint32_t sampleElapsedMs = max((uint32_t)1, now - lastRpmSampleMs);
  lastRpmPulseCount = pulses;
  lastRpmSampleMs = now;

  // Most four-wire PC fans provide two tach pulses per revolution.
  const float measuredRpm = ((float)delta * 60000.0f) / ((float)sampleElapsedMs * 2.0f);
  if (fanDemandActive && delta > 0 && measuredRpm <= MAX_VALID_RPM) {
    fanRpm = measuredRpm;
    fanTachSeen = true;
    fanHasPulseSinceDemand = true;
    lastTachPulseMs = now;
  } else if (!fanDemandActive || measuredRpm > MAX_VALID_RPM) {
    // Ignore idle coasting and implausible tach spikes.
    fanRpm = 0.0f;
  } else {
    fanRpm = 0.0f;
  }

  fanOk = fanDemandActive && fanHasPulseSinceDemand &&
          lastTachPulseMs > 0 && (now - lastTachPulseMs <= FAN_TACH_TIMEOUT_MS);
}

void updateOutputs() {
  const uint32_t now = millis();
  const bool hostFresh = hostCommandSeen && (now - lastHostCommandMs <= HOST_WATCHDOG_MS);

  if (!pwmInitOk) {
    latchFault("PWM_INIT_FAILSAFE", "LEDC initialization failed: heater OFF; fan full-speed request");
    return;
  }

  if (overTempLatched) {
    latchFault("RIG_OVER_TEMP_LOCKOUT", "DS18B20 reached 45 C: heater locked OFF; inspect the rig and restart ESP32");
    return;
  }

  if (!sensorOk) {
    setHeater(0.0f);
    if (!sensorEverHealthy && (now - bootMs < SENSOR_STARTUP_GRACE_MS)) {
      // Before the first prediction there is no heat to remove: keep fan at
      // the minimum/stop request while the DS18B20 completes startup readings.
      setFan(0.0f);
      safetyState = "SENSOR_STARTUP";
      reasonText = "Waiting for two valid DS18B20 readings: heater OFF; fan at rest";
    } else {
      latchFault("SENSOR_FAULT_FAILSAFE", "DS18B20 invalid/stale after startup: heater OFF; fan full-speed request; repair sensor then clear fault");
    }
    return;
  }

  if (hostArmedRequest && !hostFresh) {
    latchFault("HOST_TIMEOUT_FAILSAFE", "No valid PC command for 3 seconds: heater OFF; fan full-speed request; re-arm required");
    return;
  }

  if (requiresRearm) {
    forceSafeOutputs();
    safetyState = "REARM_REQUIRED";
    reasonText = "Safety lock active: inspect the cause, restore healthy feedback, then clear and manually re-arm";
    return;
  }

  if (!hostArmedRequest) {
    requestedHeaterPct = 0.0f;
    thermalControlStarted = false;
    setHeater(0.0f);
    setFan(0.0f);
    selectedTier = "WAITING";
    safetyState = "DISARMED";
    reasonText = "Outputs disarmed: heater OFF; fan at minimum/stop request";
    return;
  }

  if (sensorReadDegraded) {
    // A transient bad conversion immediately removes heater drive but does
    // not drop the active cooling tier or latch a full-speed fan fault.
    setHeater(0.0f);
    if (predictionValid && latestPredictionMode != "prediction_stale_failsafe") {
      selectedTier = tierForPrediction(requestedPredictionC);
      setFan(pwmForTier(selectedTier.c_str()));
    } else {
      selectedTier = "WAITING";
      setFan(0.0f);
    }
    safetyState = "SENSOR_RETRY";
    reasonText = "Transient DS18B20 read error (" + String(invalidSensorStreak) +
                 "/" + String(SENSOR_FAILURE_STREAK_LIMIT) + "): heater temporarily OFF while sensor retries";
    return;
  }

  if (!predictionValid || latestPredictionMode == "prediction_stale_failsafe" ||
      latestPredictionMode == "waiting_for_first_model" ||
      latestPredictionMode == "waiting") {
    // This rig uses the heater to emulate GPU heat. With no trustworthy model
    // prediction the heater is OFF, so there is no simulated heat load to cool.
    // Stay in the idle state instead of treating a temporary model gap as a
    // hardware fault that needlessly latches the fan at 100%.
    setHeater(0.0f);
    setFan(0.0f);
    selectedTier = "WAITING";
    safetyState = "WAITING_FOR_PREDICTION";
    reasonText = "Waiting for a fresh XGBoost prediction: simulated heater OFF; fan at minimum/stop request";
    return;
  }

  const char* nextTier = tierForPrediction(requestedPredictionC);
  const bool tierChanged = selectedTier != nextTier;
  const float fanDuty = pwmForTier(nextTier);
  selectedTier = nextTier;
  setFan(fanDuty);

  // Do not energize the heater until the fan has produced fresh tach pulses
  // after this demand started. Initial spin-up is allowed for 4 seconds.
  if (!fanOk) {
    setHeater(0.0f);
    if (!fanHasPulseSinceDemand && (now - fanDemandStartMs <= FAN_STARTUP_TIMEOUT_MS)) {
      safetyState = "FAN_SPINUP";
      reasonText = "Prediction received; fan starting at " + String(fanDuty, 1) + "% PWM; heater held OFF until tach pulses arrive";
    } else {
      latchFault("FAN_TACH_FAILSAFE", "Fan tachometer did not produce fresh pulses or stopped while demanded: heater OFF; fan full-speed request");
    }
    return;
  }

  setHeater(requestedHeaterPct);

  if (safetyState != "NORMAL" || tierChanged ||
      (now - lastNormalReasonUpdateMs >= 1000) ||
      !isfinite(lastReasonPredictionC) ||
      fabsf(requestedPredictionC - lastReasonPredictionC) >= 0.5f) {
    reasonText = "Predicted GPU peak " + String(requestedPredictionC, 1) + " C -> " +
                 selectedTier + " cooling tier -> fan PWM signal " + String(fanDuty, 1) + "%";
    lastReasonPredictionC = requestedPredictionC;
    lastNormalReasonUpdateMs = now;
  }
  safetyState = "NORMAL";
}

void setCommandError(const String& error) {
  lastCommandError = error;
}

void handleCommand(const char* line) {
  StaticJsonDocument<512> doc;
  const DeserializationError parseError = deserializeJson(doc, line);
  if (parseError) {
    setCommandError("JSON parse error");
    return;
  }
  if (!(String(doc["type"] | "") == "command")) return;
  if (!doc["seq"].is<int>()) {
    setCommandError("Missing/invalid sequence number");
    return;
  }
  if (!(doc["elapsed_s"].is<float>() || doc["elapsed_s"].is<int>()) ||
      !(doc["gpu_power_w"].is<float>() || doc["gpu_power_w"].is<int>()) ||
      !(doc["heater_pwm_pct"].is<float>() || doc["heater_pwm_pct"].is<int>()) ||
      !doc["arm"].is<bool>()) {
    setCommandError("Missing/invalid command fields");
    return;
  }

  const int32_t seq = doc["seq"].as<int32_t>();
  const float elapsed = doc["elapsed_s"].as<float>();
  const float gpuPower = doc["gpu_power_w"].as<float>();
  const float heaterPct = doc["heater_pwm_pct"].as<float>();
  const bool armRequest = doc["arm"].as<bool>();

  if (seq <= lastAcceptedSeq || seq < 0 || !isfinite(elapsed) || elapsed < 0.0f ||
      !isfinite(gpuPower) || gpuPower < 0.0f || !isfinite(heaterPct) ||
      heaterPct < 0.0f || heaterPct > HEATER_MAX_PWM_PCT) {
    setCommandError("Sequence or numeric value outside allowed range");
    return;
  }

  float prediction = NAN;
  bool predictionIsValid = false;
  JsonVariantConst predictionValue = doc["predicted_peak_gpu_c"];
  if (!predictionValue.isNull()) {
    if (!(predictionValue.is<float>() || predictionValue.is<int>())) {
      setCommandError("Prediction must be a number or null");
      return;
    }
    prediction = predictionValue.as<float>();
    if (!isfinite(prediction) || prediction <= -20.0f || prediction >= 150.0f) {
      setCommandError("Prediction outside allowed range");
      return;
    }
    predictionIsValid = true;
  }

  const int window = doc["prediction_window_s"] | 0;
  if (window < 0 || window > 600) {
    setCommandError("Invalid prediction window");
    return;
  }

  // A disarm command is always accepted. When the temperature sensor is
  // healthy and the measured rig temperature is below the software cutoff,
  // an explicit disarm may clear a recoverable re-arm lock without tach pulses.
  // This is safe for the prototype because the heater is forced OFF below.
  // A later arm still requires fresh fan tach pulses before heater operation.
  lastCommandError = "";
  if (!armRequest) {
    hostArmedRequest = false;
    requestedHeaterPct = 0.0f;
    // An explicit, safe disarm is itself a recovery path: it forces the
    // heater OFF and returns the fan to its idle request. Tach feedback is
    // still mandatory after re-arming, before heater output can be enabled.
    if (!overTempLatched && sensorOk && isfinite(sensorTempC) &&
        sensorTempC < RIG_SOFTWARE_CUTOFF_C && pwmInitOk) {
      requiresRearm = false;
      thermalControlStarted = false;
      selectedTier = "WAITING";
      safetyState = "DISARMED";
      reasonText = "Manual disarm accepted at safe rig temperature: heater OFF; fan at minimum/stop request";
    }
  } else {
    if (overTempLatched || !sensorOk || !pwmInitOk || requiresRearm) {
      hostArmedRequest = false;
      setCommandError("Arm rejected: check safety state and DS18B20; explicit re-arm required");
    } else {
      hostArmedRequest = true;
      requestedHeaterPct = heaterPct;
      const String incomingMode = String(doc["prediction_mode"] | "early_window");
      const bool usablePredictionMode = incomingMode != "prediction_stale_failsafe" &&
                                        incomingMode != "waiting_for_first_model" &&
                                        incomingMode != "waiting" &&
                                        incomingMode != "disarmed";
      if (predictionIsValid && usablePredictionMode) {
        thermalControlStarted = true;
      }
    }
  }

  latestGpuPowerW = gpuPower;
  requestedPredictionC = predictionIsValid ? prediction : NAN;
  predictionValid = predictionIsValid;
  latestPredictionWindowS = (uint16_t)window;
  latestPredictionMode = String(doc["prediction_mode"] | "early_window");
  lastAcceptedSeq = seq;
  lastAckSeq = seq;
  lastHostCommandMs = millis();
  hostCommandSeen = true;
  updateOutputs();
}

void emitHello() {
  StaticJsonDocument<192> doc;
  doc["type"] = "hello";
  doc["device"] = "ECO-DC-ESP32";
  doc["protocol"] = 7;
  doc["profile"] = "DS18B20+heater_MOSFET+4wire_PWM_fan_idle_until_prediction_tach_filter";
  serializeJson(doc, Serial);
  Serial.println();
}

void emitTelemetry() {
  StaticJsonDocument<1024> doc;
  doc["type"] = "telemetry";
  doc["ack_seq"] = lastAckSeq;
  // Allows the PC to continue sequence numbering after a reconnect even if
  // opening the USB port did not reset the ESP32.
  doc["last_seq"] = lastAcceptedSeq;
  doc["sensor_ok"] = sensorOk;
  doc["sensor_degraded"] = sensorReadDegraded;
  doc["sensor_invalid_streak"] = invalidSensorStreak;
  if (lastGoodSensorMs > 0) doc["sensor_sample_age_ms"] = millis() - lastGoodSensorMs;
  else doc["sensor_sample_age_ms"] = nullptr;
  if (sensorOk && isfinite(sensorTempC)) doc["sensor_temp_c"] = roundf(sensorTempC * 100.0f) / 100.0f;
  else doc["sensor_temp_c"] = nullptr;
  doc["gpu_power_w"] = roundf(latestGpuPowerW * 100.0f) / 100.0f;
  if (predictionValid) doc["predicted_peak_gpu_c"] = roundf(requestedPredictionC * 100.0f) / 100.0f;
  else doc["predicted_peak_gpu_c"] = nullptr;
  doc["prediction_window_s"] = latestPredictionWindowS;
  doc["prediction_mode"] = latestPredictionMode;
  doc["tier"] = selectedTier;
  doc["armed"] = hostArmedRequest;
  doc["requires_rearm"] = requiresRearm;
  doc["heater_pwm_requested_pct"] = roundf(requestedHeaterPct * 10.0f) / 10.0f;
  doc["heater_pwm_applied_pct"] = roundf(heaterAppliedPct * 10.0f) / 10.0f;
  doc["heater_pwm_ready"] = heaterPwmReady;
  doc["fan_pwm_ready"] = fanPwmReady;
  doc["pwm_init_ok"] = pwmInitOk;
  doc["heater_power_est_w"] = roundf(heaterEstimatedPowerW * 100.0f) / 100.0f;
  doc["fan_pwm_applied_pct"] = roundf(fanAppliedPct * 10.0f) / 10.0f;
  doc["fan_gpio_high_pct"] = roundf(fanGpioHighPct * 10.0f) / 10.0f;
  doc["fan_ok"] = fanOk;
  doc["fan_demand_active"] = fanDemandActive;
  doc["thermal_control_started"] = thermalControlStarted;
  doc["prediction_valid"] = predictionValid;
  doc["fan_tach_seen"] = fanTachSeen;
  if (isfinite(fanRpm)) doc["fan_rpm"] = roundf(fanRpm);
  else doc["fan_rpm"] = nullptr;
  doc["safety_state"] = safetyState;
  doc["reason"] = reasonText;
  doc["last_command_error"] = lastCommandError;
  doc["host_command_age_ms"] = hostCommandSeen ? (millis() - lastHostCommandMs) : 0;
  doc["rig_software_cutoff_c"] = RIG_SOFTWARE_CUTOFF_C;
  doc["heater_pwm_max_pct"] = HEATER_MAX_PWM_PCT;
  serializeJson(doc, Serial);
  Serial.println();
  lastAckSeq = -1;
}

void setup() {
  // Hardware-safe pin states before serial, sensor and PWM initialization.
  pinMode(HEATER_MOSFET_PIN, OUTPUT);
  digitalWrite(HEATER_MOSFET_PIN, LOW);
  // Preload the idle level before enabling the output driver. This avoids a
  // software-created LOW glitch when GPIO19 changes from input to output.
  digitalWrite(FAN_TRANSISTOR_PIN, HIGH); // BC547B ON; blue PWM line LOW (idle request)
  pinMode(FAN_TRANSISTOR_PIN, OUTPUT);
  pinMode(FAN_TACH_PIN, INPUT); // external 10k pull-up to 3.3V is required

  Serial.begin(SERIAL_BAUD);
  delay(250);

  heaterPwmReady = attachPwmOutput(HEATER_MOSFET_PIN, HEATER_PWM_CHANNEL,
                                   HEATER_PWM_FREQ_HZ, HEATER_PWM_BITS);
  fanPwmReady = attachPwmOutput(FAN_TRANSISTOR_PIN, FAN_PWM_CHANNEL,
                                FAN_PWM_FREQ_HZ, FAN_PWM_BITS);
  pwmInitOk = heaterPwmReady && fanPwmReady;

  setHeater(0.0f);
  setFan(0.0f);

  attachInterrupt(digitalPinToInterrupt(FAN_TACH_PIN), onFanTachPulse, FALLING);
  lastRpmSampleMs = millis();
  lastHostCommandMs = millis();
  bootMs = millis();

  ds18b20.begin();
  ds18b20.setResolution(9); // 0.5 C resolution for faster thermal feedback
  ds18b20.setWaitForConversion(false);
  ds18b20.requestTemperatures();
  sensorConversionPending = true;
  lastSensorRequestMs = millis();

  if (!pwmInitOk) {
    safetyState = "PWM_INIT_FAILSAFE";
    reasonText = "LEDC PWM initialization failed: heater OFF; fan transistor released";
    requiresRearm = true;
  }

  emitHello();
  lastHelloMs = millis();
}

void loop() {
  static String line;

  while (Serial.available()) {
    const char ch = (char)Serial.read();
    if (ch == '\n') {
      if (line.length() > 0) handleCommand(line.c_str());
      line = "";
    } else if (ch != '\r') {
      if (line.length() < 500) line += ch;
      else {
        line = "";
        setCommandError("Command line exceeded 500 characters");
      }
    }
  }

  readTemperatureAsync();
  updateRpmAndFanHealth();
  updateOutputs();

  const uint32_t now = millis();
  if (now - lastHelloMs >= HELLO_PERIOD_MS) {
    emitHello();
    lastHelloMs = now;
  }
  if (now - lastTelemetryMs >= TELEMETRY_PERIOD_MS) {
    emitTelemetry();
    lastTelemetryMs = now;
  }

  delay(5);
}
