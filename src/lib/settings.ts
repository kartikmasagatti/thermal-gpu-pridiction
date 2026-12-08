export const WINDOWS_S = [10, 30, 60, 120, 180, 240, 300, 360, 600] as const;

export const PREDICTION_INTERVAL_S = 10;

export const TIER_BOUNDS_C = [35.0, 45.0, 71.0] as const;

export const PWM_BY_TIER: Record<string, number> = {
  Low: 30.0,
  Medium: 30.0,
  High: 47.8,
  Critical: 100.0,
};

export const BAUD_RATE = 115200;
export const SERIAL_STALE_S = 5.0;
export const HEATER_RESISTANCE_OHM = 15.0;
export const HEATER_SUPPLY_V = 12.0;
export const HEATER_MAX_POWER_W =
  (HEATER_SUPPLY_V * HEATER_SUPPLY_V) / HEATER_RESISTANCE_OHM; // 9.6 W at 100% duty
export const HEATER_MAX_PWM_PCT = 60.0;
export const HEATER_MAX_SAFE_POWER_W =
  (HEATER_MAX_POWER_W * HEATER_MAX_PWM_PCT) / 100.0; // 5.76 W
export const RIG_SOFTWARE_CUTOFF_C = 45.0;
export const FAN_IDLE_PWM_PCT = 0.0;
export const FAN_FAILSAFE_PWM_PCT = 100.0;
export const FIRMWARE_PROTOCOL = 7;

export type FeatureKey =
  | 'power_draw_w'
  | 'util_gpu_pct'
  | 'util_mem_pct'
  | 'mem_used_mib'
  | 'mem_free_mib'
  | 'temp_gpu_c'
  | 'temp_mem_c';

export interface FeatureSpec {
  key: FeatureKey;
  label: string;
  unit: string;
}

export const FEATURES: readonly FeatureSpec[] = [
  { key: 'power_draw_w', label: 'GPU power draw', unit: 'W' },
  { key: 'util_gpu_pct', label: 'GPU core utilization', unit: '%' },
  { key: 'util_mem_pct', label: 'GPU memory utilization', unit: '%' },
  { key: 'mem_used_mib', label: 'GPU memory used', unit: 'MiB' },
  { key: 'mem_free_mib', label: 'GPU memory free', unit: 'MiB' },
  { key: 'temp_gpu_c', label: 'GPU temperature', unit: '°C' },
  { key: 'temp_mem_c', label: 'GPU memory temperature', unit: '°C' },
];

export const FEATURE_KEYS: readonly FeatureKey[] = FEATURES.map((f) => f.key);

export const MODEL_FEATURES = [
  'early_power_draw_W',
  'early_utilization_gpu_pct',
  'early_utilization_memory_pct',
  'early_memory_used_MiB',
  'early_memory_free_MiB',
  'early_temperature_gpu',
  'early_temperature_memory',
] as const;

export const RUNTIME_TO_MODEL: Record<FeatureKey, (typeof MODEL_FEATURES)[number]> = {
  power_draw_w: 'early_power_draw_W',
  util_gpu_pct: 'early_utilization_gpu_pct',
  util_mem_pct: 'early_utilization_memory_pct',
  mem_used_mib: 'early_memory_used_MiB',
  mem_free_mib: 'early_memory_free_MiB',
  temp_gpu_c: 'early_temperature_gpu',
  temp_mem_c: 'early_temperature_memory',
};

export const COLUMN_ALIASES: Record<FeatureKey, readonly string[]> = {
  power_draw_w: [
    'power_draw_w',
    'power_draw',
    'power_w',
    'gpu_power_w',
    'gpu_power [w]',
    'gpu power [w]',
    'power.draw [w]',
    'power.draw',
  ],
  util_gpu_pct: [
    'utilization_gpu_pct',
    'utilization_gpu',
    'util_gpu',
    'gpu_util',
    'gpu_utilization',
    'gpu_core_load_pct',
    'gpu core load [%]',
    'utilization.gpu [%]',
  ],
  util_mem_pct: [
    'utilization_memory_pct',
    'utilization_memory',
    'util_mem',
    'mem_util',
    'gpu_memory_controller_load_pct',
    'gpu memory controller load [%]',
    'utilization.memory [%]',
    'gpu memory usage [%]',
  ],
  mem_used_mib: [
    'memory_used_mib',
    'memory_used',
    'mem_used',
    'gpu_memory_allocated_mib',
    'gpu memory allocated [mib]',
    'gpu memory allocated [mb]',
    'memory.used [mib]',
  ],
  mem_free_mib: [
    'memory_free_mib',
    'memory_free',
    'mem_free',
    'gpu_memory_available_mib',
    'gpu memory available [mib]',
    'gpu memory available [mb]',
    'memory.free [mib]',
  ],
  temp_gpu_c: [
    'temperature_gpu',
    'temp_gpu',
    'gpu_temp',
    'temperature.gpu',
    'temperature_gpu_c',
    'gpu temperature [°c]',
    'gpu temperature [\ufffdc]',
  ],
  temp_mem_c: [
    'temperature_memory',
    'temp_memory',
    'mem_temp',
    'memory_temp',
    'temperature.memory',
    'gpu_memory_junction_temperature_c',
    'gpu memory junction temperature [°c]',
    'gpu memory junction temperature [\ufffdc]',
  ],
};

export const FAULT_STATES = new Set([
  'SENSOR_FAULT_FAILSAFE',
  'RIG_OVER_TEMP_LOCKOUT',
  'HOST_TIMEOUT_FAILSAFE',
  'FAN_TACH_FAILSAFE',
  'PWM_INIT_FAILSAFE',
  'REARM_REQUIRED',
  'FIRMWARE_FAULT',
]);
