export interface TelemetryPacket {
  type?: string;
  ack_seq?: number | null;
  last_seq?: number | null;
  gpu_power_w?: number | null;
  predicted_peak_gpu_c?: number | null;
  prediction_window_s?: number | null;
  prediction_mode?: string | null;
  sensor_temp_c?: number | null;
  sensor_ok?: boolean | null;
  sensor_degraded?: boolean | null;
  sensor_invalid_streak?: number | null;
  sensor_sample_age_ms?: number | null;
  host_command_age_ms?: number | null;
  tier?: string | null;
  heater_pwm_requested_pct?: number | null;
  heater_pwm_applied_pct?: number | null;
  heater_power_est_w?: number | null;
  fan_pwm_applied_pct?: number | null;
  fan_gpio_high_pct?: number | null;
  fan_rpm?: number | null;
  fan_demand_active?: boolean | null;
  fan_ok?: boolean | null;
  pwm_init_ok?: boolean | null;
  requires_rearm?: boolean | null;
  armed?: boolean | null;
  safety_state?: string | null;
  reason?: string | null;
  last_command_error?: string | null;
  serial_latency_ms?: number | null;
  _received_monotonic?: number;
}

export function canClearRecoveredFault(
  telemetry: TelemetryPacket | null,
  opts: {
    linkConnected: boolean;
    linkReady: boolean;
    sequenceSynced: boolean;
    cutoffC: number;
  }
): boolean {
  if (!(opts.linkConnected && opts.linkReady && opts.sequenceSynced)) {
    return false;
  }
  if (!telemetry || typeof telemetry !== 'object') {
    return false;
  }
  if (telemetry.requires_rearm !== true) {
    return false;
  }
  if (telemetry.sensor_ok !== true) {
    return false;
  }
  if (telemetry.pwm_init_ok !== true) {
    return false;
  }
  if (
    telemetry.safety_state === 'RIG_OVER_TEMP_LOCKOUT' ||
    telemetry.safety_state === 'PWM_INIT_FAILSAFE'
  ) {
    return false;
  }
  if (telemetry.sensor_temp_c === null || telemetry.sensor_temp_c === undefined) {
    return false;
  }
  const temperature = Number(telemetry.sensor_temp_c);
  const cutoff = Number(opts.cutoffC);
  if (!Number.isFinite(temperature) || !Number.isFinite(cutoff)) {
    return false;
  }
  return temperature < cutoff;
}
