"""Scale a GPU workload power trace to the prototype's capped heater duty."""
from __future__ import annotations

import math
from config import settings as S


def heater_command_from_gpu_power(power_w: float, min_gpu_w: float, max_gpu_w: float) -> dict[str, float]:
    """Map the observed GPU-power range to 0..HEATER_MAX_PWM_PCT duty.

    Heater power is an estimate for the 12 V / 15 ohm test resistor. It is not
    the GPU's actual power or a measured heater wattage.
    """
    p = float(power_w)
    pmin = float(min_gpu_w)
    pmax = float(max_gpu_w)
    if not all(map(math.isfinite, (p, pmin, pmax))):
        raise ValueError("GPU power mapping needs finite values.")
    if min(p, pmin, pmax) < 0:
        raise ValueError("GPU power values cannot be negative.")

    if pmax <= pmin:
        duty = 0.0
    else:
        normalized = max(0.0, min(1.0, (p - pmin) / (pmax - pmin)))
        duty = S.HEATER_MAX_PWM_PCT * normalized

    target_w = S.HEATER_MAX_POWER_W * duty / 100.0
    return {
        "heater_pwm_pct": round(duty, 2),
        "heater_target_w": round(target_w, 2),
    }
