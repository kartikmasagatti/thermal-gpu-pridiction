import { HEATER_MAX_POWER_W, HEATER_MAX_PWM_PCT } from './settings.ts';

export interface HeaterCommand {
  heater_pwm_pct: number;
  heater_target_w: number;
}

export function heaterCommandFromGpuPower(
  powerW: number,
  minGpuW: number,
  maxGpuW: number
): HeaterCommand {
  const p = Number(powerW);
  const pmin = Number(minGpuW);
  const pmax = Number(maxGpuW);
  if (!Number.isFinite(p) || !Number.isFinite(pmin) || !Number.isFinite(pmax)) {
    throw new Error('GPU power mapping needs finite values.');
  }
  if (Math.min(p, pmin, pmax) < 0) {
    throw new Error('GPU power values cannot be negative.');
  }

  let duty = 0.0;
  if (pmax > pmin) {
    const normalized = Math.max(0.0, Math.min(1.0, (p - pmin) / (pmax - pmin)));
    duty = HEATER_MAX_PWM_PCT * normalized;
  }

  const targetW = (HEATER_MAX_POWER_W * duty) / 100.0;
  return {
    heater_pwm_pct: Math.round(duty * 100) / 100,
    heater_target_w: Math.round(targetW * 100) / 100,
  };
}
