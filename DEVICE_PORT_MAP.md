# ECO-DC — actual prototype pin map and serial protocol v7

## 1. ESP32 DevKit V1 connections

| ESP32 pin | Component | Connection |
|---|---|---|
| GPIO 4 | DS18B20 DATA | Sensor DATA; add 4.7 kΩ from DATA to 3.3 V |
| 3V3 | DS18B20 VCC | Sensor supply |
| GND | DS18B20 GND | Common ground |
| GPIO 18 | AO3400A gate driver | GPIO18 → 100 Ω → MOSFET gate; 10 kΩ from gate to source/GND |
| GPIO 19 | BC547B base | GPIO19 → 1 kΩ → base; 10 kΩ from base to emitter/GND |
| GPIO 34 | Fan yellow tach | External 10 kΩ pull-up from tach signal to 3.3 V; GPIO34 is input-only |
| GND | MOSFET source / BC547B emitter | Common GND with 12 V adapter negative |
| USB | PC | Programming and JSON-lines serial at 115200 baud |

## 2. AVC four-wire fan used in this prototype

These wire colors reflect the user's specific fan wiring, not a universal color standard. Verify the fan's label or datasheet before connecting power.

| Fan wire | Function | Connection |
|---|---|---|
| Red | +12 V | 12 V adapter positive through an appropriately rated branch fuse |
| Black | GND | Common GND |
| Blue | PWM control input | BC547B collector; never connect directly to ESP32 GPIO or 12 V |
| Yellow | Tachometer output | GPIO34; external 10 kΩ pull-up to 3.3 V |

BC547B wiring: emitter → common GND; collector → fan blue PWM wire; base → GPIO19 through 1 kΩ; 10 kΩ base-to-emitter pull-down. The transistor acts as an open-collector sink and inverts the PWM waveform. The fan's internal pull-up provides the released/high state. Do not add a 12 V pull-up to the blue PWM wire.

The firmware produces a 25 kHz fan-control signal. On ESP32 Arduino core 2.x, 3.x and 4.x it explicitly assigns the heater and fan outputs to separate LEDC timers (channels 0 and 8), preventing the 1 kHz heater setup from reconfiguring the fan timer or vice versa. At boot, while disarmed, and while waiting for the first valid prediction, it requests 0% duty at the blue control input (minimum/stop request). Once a prediction arrives, it applies that tier's duty. Persistent sensor, fan-tach, PWM-init and armed-host-timeout faults request 100% (full speed). A missing/stale prediction leaves the simulated heater OFF and fan idle until a fresh model result arrives. A physical zero-RPM stop is fan-model-dependent. With the BC547B open-collector stage, GPIO19 duty is inverted so the blue fan PWM input receives the requested duty. Its reported `fan_pwm_applied_pct` is the requested high-duty percentage at the fan control input; it is not an RPM measurement. `fan_rpm` is calculated from tach pulses, assuming two pulses per revolution.

## 3. Heater power path

```text
12 V adapter positive
  → correctly DC-rated fuse
  → independent normally-closed thermal cutoff
  → 15 Ω / 25 W aluminium resistor
  → AO3400A DRAIN

AO3400A SOURCE → common GND / 12 V adapter negative
ESP32 GPIO18 → 100 Ω → AO3400A GATE
10 kΩ pull-down from GATE to SOURCE/GND
```

The resistor must be securely mounted to a suitable heatsink. Do not route heater current through a breadboard. Verify the AO3400A breakout's actual Gate/Drain/Source pad order before connecting it. At 12 V, the 15 Ω resistor is approximately 9.6 W at 100% duty; firmware caps the heater at 60%, approximately 5.76 W estimated.

The fuse, independent thermal cutoff, manual emergency disconnect and heatsink mounting are mandatory. The firmware's 45 °C cutoff is an additional software safeguard only.

## 4. PC → ESP32 command

One newline-terminated JSON object is sent every replay second:

```json
{"type":"command","seq":1,"elapsed_s":1,"gpu_power_w":50.0,"heater_pwm_pct":30.0,"predicted_peak_gpu_c":72.5,"prediction_window_s":10,"prediction_mode":"exclusive_rolling_window","arm":false}
```

- `seq` increases for every command. Telemetry includes `last_seq` so a newly opened PC session can synchronize after reconnecting without resetting the ESP32.
- `heater_pwm_pct` must be 0–60. When `arm` is false, the PC sends 0.
- `predicted_peak_gpu_c` is a model result or `null` until a valid prediction exists.
- `prediction_window_s` is 0 or one of the supplied model windows.
- `arm` is an explicit operator-controlled permission; false always requests heater OFF.

## 5. ESP32 → PC telemetry

JSON telemetry is emitted every 100 ms. Important fields:

| Field | Meaning |
|---|---|
| `sensor_ok`, `sensor_temp_c` | DS18B20 validity and physical heatsink temperature |
| `fan_ok`, `fan_tach_seen`, `fan_demand_active`, `fan_rpm` | Tachometer health while fan demand is active, whether pulses have ever been detected, whether the fan is currently commanded to run, and measured RPM estimate |
| `gpu_power_w`, `predicted_peak_gpu_c`, `prediction_window_s` | Last PC workload/prediction input received |
| `heater_pwm_requested_pct` | Heater duty requested by the PC |
| `heater_pwm_applied_pct`, `heater_pwm_ready` | Heater PWM duty currently applied and heater PWM initialization status |
| `heater_power_est_w` | Estimated resistor power from duty, 12 V and nominal 15 Ω |
| `fan_pwm_applied_pct`, `fan_pwm_ready` | Requested duty at the fan PWM control input and fan PWM initialization status |
| `fan_gpio_high_pct` | GPIO19 duty before BC547B inversion |
| `tier` | Cooling tier selected locally by the ESP32 from predicted GPU peak |
| `armed`, `requires_rearm`, `pwm_init_ok` | Hardware arm state, latched re-arm requirement, and combined fan/heater PWM initialization result |
| `ack_seq` | Most recently acknowledged PC command sequence (cleared after the telemetry packet) |
| `last_seq` | ESP32's last accepted command sequence, retained for PC reconnect synchronization |
| `safety_state`, `reason`, `last_command_error` | Device state and diagnostic text; `SENSOR_STARTUP` is a normal boot wait state, not a latched fault |

## 6. Local firmware behavior

1. Boot/disarmed/before first prediction: heater OFF; fan signal requested at 0% (minimum/stop request).
2. Requires two consecutive valid DS18B20 readings before the sensor is healthy.
3. Fan tach pulses are not required while the fan is idle. After a prediction commands a fan tier, fresh tach pulses are required before heater PWM is enabled.
4. At boot, the fan is requested at 0%. The DS18B20 gets a 5-second startup grace period to produce two valid readings; heater remains OFF throughout. After a valid prediction arrives, the ESP32 applies its cooling-tier duty, waits for fresh tach pulses, then allows heater PWM.
5. Heater duty is hard-limited to 60%; DS18B20 at or above 45 °C latches an overtemperature lockout.
6. Sensor fault, fan tach fault, PWM initialization failure or loss of PC commands for 3 seconds after the PC keepalive lease expires forces heater OFF and fan 100%, and requires explicit safe disarm/re-arm. Overtemperature requires ESP32 restart after inspection and cooling.
7. Before the first prediction, fan stays at a 0% minimum/stop request and heater stays OFF. With a valid prediction, ESP32 selects the configured fan tier/PWM locally. If a prediction becomes stale while armed, the simulated heater is switched OFF and the fan returns to its idle request. Faults after a cooling tier has started request 100% fan; a fault before the first tier keeps the fan idle because the simulated heater has never been enabled. Overtemperature always requests 100% fan.

The DS18B20 senses the physical heater/heatsink. It is not the laptop GPU temperature. Current and predicted GPU temperatures come from the CSV/model path.

## V7 stability and temperature timing

The PC sends foreground commands during replay and a background worker every 750 ms. The worker repeats the complete `type:"command"` JSON packet with a fresh sequence number; it is not a separate keepalive message type. It remains active only while the foreground app has refreshed its 10-second lease. After 2.5 seconds without a fresh foreground update, the worker sets heater PWM to 0%. If the app stops updating or exits, the worker expires and the ESP32 3-second command watchdog then requests the fault-safe outputs.

The DS18B20 uses nonblocking 9-bit conversions (0.5 C resolution). The firmware starts a conversion every 125 ms, waits 100 ms, and publishes telemetry every 100 ms. The UI sensor card refreshes every 250 ms. One invalid conversion is treated as a transient retry: heater OFF, current fan tier retained; five consecutive invalid conversions or 2.5 seconds without a good sample latch the sensor fail-safe.


## V7 control and recovery notes
- Before the first armed, usable prediction: fan 0% request, heater 0%. Startup sensor/PWM/host faults keep fan idle and block heater arming; overtemperature remains an unconditional full-fan override.
- Once an armed prediction starts a cooling tier, a subsequent sensor, fan-tach or host-watchdog fault forces heater OFF and requests 100% fan.
- The fan tach ISR rejects edges closer than 1.5 ms to reduce false RPM spikes. A tach signal is expected only while a nonzero cooling tier or active fail-safe fan request is present.
- A recoverable latch may be cleared by an explicit operator disarm when the DS18B20 is healthy, the measured rig temperature is below 45 °C, and PWM initialization is good. This is deliberately allowed even with zero fan RPM: it returns the ESP32 to DISARMED with heater OFF and fan idle request; it does not certify the fan. After a later re-arm, fresh tach pulses remain mandatory before heater PWM is enabled. Overtemperature and PWM-initialization lockouts are not clearable by this UI action.


## V10 matched-release recovery correction

The dashboard's **Clear recovered fault / disarm** action is available for a recoverable safety latch when the serial link is connected, protocol/sequence synchronized, DS18B20 is healthy, temperature is below 45 °C, and PWM initialization succeeded. It intentionally does not require `fan_ok`, because a fan-tach latch is precisely the state where fresh RPM may be absent. The explicit disarm causes the ESP32 to force heater PWM to 0%, clear the recoverable latch, and request the fan's idle PWM state. This is not a fan health confirmation. The firmware continues to require new tach pulses following a subsequent nonzero cooling-tier command before it will apply heater PWM.
