"""ECO-DC simplified one-CSV / one-ESP32 configuration."""

WINDOWS_S = [10, 30, 60, 120, 180, 240, 300, 360, 600]
# Exclusive staged model progression:
# 10s model owns predictions from t=10 until t=29; 30s takes over at t=30;
# 60s takes over at t=60; and so on. The active model refreshes every 10 s
# using only its own latest N one-second rows. Shorter models stop when a
# longer-window threshold is reached. The supplied models were trained on
# early windows, so later rolling use is experimental pending validation.
PREDICTION_INTERVAL_S = 10

# Kept from the supplied project configuration. These are prototype/paper values,
# not yet calibrated against the purchased Fourdot fan and physical test rig.
TIER_BOUNDS_C = (35.0, 45.0, 71.0)  # Low <35, Medium <45, High <71, Critical >=71
PWM_BY_TIER = {
    "Low": 30.0,
    "Medium": 30.0,
    "High": 47.8,
    "Critical": 100.0,
}

# Hardware profile expected by the matching firmware.
BAUD_RATE = 115200
SERIAL_STALE_S = 5.0
HEATER_RESISTANCE_OHM = 15.0
HEATER_SUPPLY_V = 12.0
HEATER_MAX_POWER_W = (HEATER_SUPPLY_V ** 2) / HEATER_RESISTANCE_OHM  # 9.6 W at 100% duty
# Match the proven standalone V4 heater test until physical commissioning is complete.
HEATER_MAX_PWM_PCT = 60.0
HEATER_MAX_SAFE_POWER_W = HEATER_MAX_POWER_W * HEATER_MAX_PWM_PCT / 100.0  # 5.76 W
RIG_SOFTWARE_CUTOFF_C = 45.0
FAN_IDLE_PWM_PCT = 0.0
FAN_FAILSAFE_PWM_PCT = 100.0
FIRMWARE_PROTOCOL = 7

FEATURES = [
    ("power_draw_w", "GPU power draw", "W"),
    ("util_gpu_pct", "GPU core utilization", "%"),
    ("util_mem_pct", "GPU memory utilization", "%"),
    ("mem_used_mib", "GPU memory used", "MiB"),
    ("mem_free_mib", "GPU memory free", "MiB"),
    ("temp_gpu_c", "GPU temperature", "°C"),
    ("temp_mem_c", "GPU memory temperature", "°C"),
]
FEATURE_KEYS = [x[0] for x in FEATURES]

COLUMN_ALIASES = {
    "power_draw_w": ["power_draw_w", "power_draw", "power_w", "gpu_power_w", "gpu_power [w]", "gpu power [w]", "power.draw [w]", "power.draw"],
    "util_gpu_pct": ["utilization_gpu_pct", "utilization_gpu", "util_gpu", "gpu_util", "gpu_utilization", "gpu_core_load_pct", "gpu core load [%]", "utilization.gpu [%]"],
    "util_mem_pct": ["utilization_memory_pct", "utilization_memory", "util_mem", "mem_util", "gpu_memory_controller_load_pct", "gpu memory controller load [%]", "utilization.memory [%]", "gpu memory usage [%]"],
    "mem_used_mib": ["memory_used_mib", "memory_used", "mem_used", "gpu_memory_allocated_mib", "gpu memory allocated [mib]", "gpu memory allocated [mb]", "memory.used [mib]"],
    "mem_free_mib": ["memory_free_mib", "memory_free", "mem_free", "gpu_memory_available_mib", "gpu memory available [mib]", "gpu memory available [mb]", "memory.free [mib]"],
    "temp_gpu_c": ["temperature_gpu", "temp_gpu", "gpu_temp", "temperature.gpu", "temperature_gpu_c", "gpu temperature [°c]", "gpu temperature [�c]"],
    "temp_mem_c": ["temperature_memory", "temp_memory", "mem_temp", "memory_temp", "temperature.memory", "gpu_memory_junction_temperature_c", "gpu memory junction temperature [°c]", "gpu memory junction temperature [�c]"],
}
