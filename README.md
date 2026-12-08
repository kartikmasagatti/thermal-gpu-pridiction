# ECO-DC — integrated control dashboard

A Windows desktop workflow for the ECO-DC prototype:

**GPU CSV → one-second replay → XGBoost peak-temperature prediction → PC-to-ESP32 command → heater PWM + fan PWM → ESP32-to-PC sensor and actuator feedback.**

The dashboard uses Streamlit. The ESP32 is the real-time hardware controller; it enforces the output limits and fail-safe states locally even if the PC app or USB serial link stops.

## 1. Files and requirements

- `app.py` — dashboard and CSV replay.
- `src/` — CSV preparation, heater scaling, model scheduling, prediction and USB serial link.
- `models/` — the nine supplied XGBoost model files (unchanged).
- `firmware/esp32/ECO_DC_ESP32.ino` — integrated ESP32 firmware. The root `ECO_DC_ESP32.ino` is an identical copy.
- `tests/` — automated software checks.

Install Python 3.11 or 3.12 x64. Arduino IDE should have the ESP32 board package and these libraries installed: **OneWire**, **DallasTemperature**, and **ArduinoJson 6.x**.

## 2. Windows launch

1. Extract this ZIP into a normal writable folder (not inside Program Files or a cloud-sync folder).
2. Double-click `setup_windows.bat` once. It creates `.venv` and installs the Python requirements.
3. Double-click `run_tests.bat`. Continue only if the tests pass.
4. Upload `firmware/esp32/ECO_DC_ESP32.ino` to the ESP32-WROOM-32 / ESP32 Dev Module using Arduino IDE.
5. Close Arduino Serial Monitor. Connect the ESP32 to the PC by USB.
6. Double-click `run_dashboard.bat`, open the local Streamlit URL shown in the terminal, select the ESP32 COM port and click **Connect**. Close Arduino Serial Monitor/Plotter first; the dashboard opens the port with DTR/RTS held low and waits for the repeating protocol-v7 handshake.
7. Upload one NVIDIA-SMI/HWiNFO-prepared CSV. Check the seven GPU feature mappings, then click **Prepare one-second replay**.
8. Click **Start / resume**. Wait for live DS18B20 readings, confirm the hardware checklist, then click **Arm hardware**. The fan stays at its 0% minimum/stop request until the first valid prediction; tach pulses are checked only after the fan is commanded to start.

The dashboard can also prepare CSV data and run predictions with the ESP32 disconnected. In offline mode, no physical output commands are sent.

## 3. Exact signal flow

### PC → ESP32 (one JSON command per replay second)

The PC sends current CSV GPU power, the scaled heater PWM request, the latest active XGBoost peak prediction (or `null` before a prediction exists), the active model window, and the explicit arm/disarm state.

- Heater mapping: minimum-to-maximum GPU power in the uploaded job is scaled to **0–60% heater PWM**.
- Heater load: 12 V across 15 Ω is 9.6 W at 100% duty; the current 60% commissioning cap means **up to about 5.76 W estimated**.
- This is a small thermal-load emulator. It does not reproduce the GPU's actual electrical or thermal power.

### ESP32 sensor and actuator responsibilities

- **DS18B20 / GPIO 4:** measures the physical resistor/heatsink temperature. It is a heater safety sensor, not the laptop/NVIDIA GPU-temperature input.
- **AO3400A / GPIO 18:** controls the 12 V heater with 1 kHz PWM, hard-limited in firmware to 60%.
- **Fan PWM / GPIO 19:** controls the fan's blue PWM wire through the BC547B open-collector stage at 25 kHz, using LEDC channel 8 (separate group from heater channel 0). Fan speed tier is selected locally from the latest XGBoost predicted GPU peak. Before the first valid prediction and while disarmed, the fan receives a 0% minimum/stop request. Once a prediction arrives, the ESP32 applies the selected cooling tier and waits for fresh tach pulses before enabling the heater. Faults after a cooling tier has started request 100% fan and force the heater OFF; a startup fault before any prediction keeps the fan idle because the simulated heater has never been enabled. Missing/stale XGBoost prediction turns the simulated heater OFF and leaves the fan idle until a new prediction arrives.
- **Fan tach / GPIO 34:** reads the fan's yellow tach wire. RPM is returned to the dashboard. A missing/stale tach signal while armed forces the heater OFF and requests full fan.
- **ESP32 → PC:** telemetry is returned every 100 ms and includes the DS18B20 reading/health, fan PWM request, fan RPM/health, heater PWM applied, estimated heater watts, selected cooling tier, command acknowledgement, last accepted command sequence and safety state.

The fan tier thresholds and PWM values in `config/settings.py`/firmware are the supplied prototype values, not values independently calibrated in this package. The supplied model files were not retrained.

## 4. Hardware map and essential protection

Use `DEVICE_PORT_MAP.md` for the complete wiring map. The documented wire colors match the user's AVC fan wiring: **red = +12 V, black = GND, blue = PWM, yellow = tachometer**. Verify the exact fan label/datasheet before powering it; wire colors are not universal across all fans.

The heater branch must include a correctly DC-rated fuse and an independent normally-closed thermal cutoff in series with the heater. The resistor must be securely mounted to its heatsink. Use a manual power disconnect. All grounds must be common, but never route heater or fan current through ESP32 pins, a breadboard or thin signal wiring.

**Do not energize the heater until the fuse, independent thermal cutoff, emergency disconnect, heatsink mounting, MOSFET module pinout, transistor pinout, fan pinout and 12 V supply capacity have been checked on the actual parts.** The 45 °C firmware cutoff is a secondary software safeguard, not a substitute for the physical cutoff.

## 5. XGBoost input requirements and limits

Each trained model expects these seven GPU features: GPU power, GPU utilization, GPU memory utilization, GPU memory used, GPU memory free, GPU temperature and GPU memory temperature. The dashboard requires all seven mapped to actual GPU telemetry. Do not substitute CPU temperature, system RAM or the DS18B20 value for a missing GPU feature. If the laptop GPU does not expose memory temperature, the current seven-feature models cannot make a valid prediction from that source.

The nine supplied models are included unchanged. The software uses the exclusive staged schedule: the 10 s model first, then 30 s, 60 s, 120 s, 180 s, 240 s, 300 s, 360 s and 600 s, with one active model refreshed every 10 seconds. The models were trained on early observation windows; using trailing windows later in a replay is an experimental runtime adaptation and must be validated on held-out jobs before claiming predictive accuracy.

## 6. Troubleshooting

- **No COM port / access denied:** connect the ESP32 by a data-capable USB cable, close Arduino Serial Monitor/Plotter and every other serial application, then reselect the refreshed COM port. After USB reconnect, wait for the repeating protocol-v7 hello and first telemetry packet.
- **Waiting for firmware:** upload the integrated protocol-v7 sketch. The firmware repeats its hello packet every 2 seconds so a USB-triggered board reset does not require a manual reconnect. The PC waits for the first telemetry packet and synchronizes `last_seq` before sending commands. The heater PWM uses LEDC channel 0 and the fan PWM uses channel 8 (separate timer groups on ESP32-WROOM-32). Fan command is 0% at boot/disarm and while waiting for the first prediction; a valid prediction selects the configured cooling tier. Faults after a cooling tier has started and an armed host timeout request 100% fan; startup faults before the first tier keep the fan idle and block heater arming. The fan's true zero-RPM behavior depends on the physical fan model. The DS18B20 receives a 5-second startup grace period before an absent/invalid sensor becomes a latched fault.
- **Sensor fault:** check DS18B20 VCC, GND, DATA, and the 4.7 kΩ DATA-to-3.3 V pull-up.
- **Fan tach fault / Arm unavailable:** check fan power, yellow tach wire, GPIO 34, and the external 10 kΩ pull-up to 3.3 V. No tach pulses are expected while the fan is at its 0% request before prediction. After a prediction starts the fan, the ESP32 requires fresh tach pulses before enabling heater PWM. If `pwm_init_ok` is false before a cooling tier, the ESP32 reports PWM initialization failure, keeps the heater OFF and holds the fan at idle; if a tier had already started, the fan output is released for the full-speed fail-safe.
- **Safety lock / re-arm required:** heater output is forced OFF. When the DS18B20 is healthy, below 45 °C, and PWM initialization is good, **Clear recovered fault / disarm** sends an explicit disarm even if fan RPM is still zero. This only returns the rig to DISARMED with the heater OFF; it does not declare the fan healthy. After a later re-arm, the ESP32 still requires fresh tach pulses after a cooling tier is requested before it can enable heater PWM. Overtemperature and PWM-init lockouts cannot be cleared by this button.
- **No heater response:** first verify the dashboard reports command acknowledgement and nonzero `heater_pwm_applied_pct`; then inspect the MOSFET gate/source wiring with the 12 V heater branch disconnected. Do not treat a software PWM label as proof of heater current.

## 7. Verification boundary

The Python package includes automated tests for CSV preparation, prediction scheduling, the 60% heater cap, serial command validation and firmware/configuration agreement. Physical hardware operation must still be checked on the actual ESP32, fan, DS18B20, MOSFET, heater, adapter and safety cutoff. A reported PWM duty is a commanded setting, not a current or voltage measurement. Heater watts and fan speed are estimates/telemetry, not a certified safety measurement.

### V7 timing and recovery behavior

- The DS18B20 is sampled asynchronously at 9-bit resolution (0.5 C resolution): a nonblocking conversion is started every 125 ms and read after the 100 ms conversion allowance. ESP32 JSON telemetry is emitted every 100 ms; the hardware status panel refreshes every 250 ms.
- A transient invalid DS18B20 sample immediately forces heater PWM to 0% while the current predicted fan tier is retained. Five consecutive invalid samples or a sample older than 2.5 seconds latch the sensor fault. If thermal control had already started, the fan requests 100%; before the first cooling tier, the fan remains idle and heater arming is blocked.
- The PC command link has a background worker every 750 ms. It repeats the complete `type:"command"` JSON packet with a fresh sequence number, so it is accepted by the same firmware command parser (there is no separate keepalive message type). It runs only while the foreground app has refreshed its 10-second lease. If no fresh foreground update arrives for 2.5 seconds, the repeated command sets heater PWM to 0% while preserving the current arm/prediction state. If the application stops updating or exits, the worker expires and the ESP32 3-second watchdog takes over.
- A short telemetry display gap no longer locally disarms the session. The PC sends 0% heater PWM until telemetry returns, while the ESP32 independently enforces sensor and overtemperature protection.
- The nine XGBoost models are loaded during CSV preparation, before replay and hardware arming, avoiding model-load delay at the first 10-second prediction.
- A missing/stale prediction keeps the simulated heater OFF and fan at its idle request. The physical sensor, fan tach, PWM and PC-command watchdog faults retain their full-fan fail-safe.

- V7 adds a 1.5 ms tach edge filter to reject noise spikes and only requires tach confirmation when the fan is actually demanded.


### Final recovery correction (matched PC + ESP32 release)

The dashboard now allows an explicit safe disarm during a recoverable fan-tach safety lock when the DS18B20 is healthy and below the 45 °C cutoff and both PWM outputs initialized successfully. This resolves the prior UI/firmware deadlock where the dashboard required `fan_ok` before enabling the disarm button, even though a tach-failure lock necessarily reports no fresh RPM. Clearing the latch means **DISARMED, heater OFF, fan at its idle command**; it does not certify the fan. Fan tachometer confirmation remains mandatory after re-arming and before heater PWM can be applied. The dashboard labels this state `DISARMED · SAFETY LOCK` until the ESP32 confirms the cleared state in telemetry.
