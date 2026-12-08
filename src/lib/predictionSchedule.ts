export function selectActiveWindow(
  completedSeconds: number,
  windowsS: readonly number[]
): number | null {
  const completed = Math.trunc(completedSeconds);
  if (completed < 0) {
    throw new Error('completed_seconds cannot be negative');
  }
  const windows = Array.from(new Set(windowsS.map((v) => Math.trunc(v)))).sort(
    (a, b) => a - b
  );
  if (windows.some((w) => w <= 0)) {
    throw new Error('every model window must be a positive integer');
  }
  const eligible = windows.filter((w) => w <= completed);
  return eligible.length > 0 ? eligible[eligible.length - 1] : null;
}

export function activeModelDue(
  completedSeconds: number,
  activeWindowS: number | null,
  intervalS: number = 10
): boolean {
  const completed = Math.trunc(completedSeconds);
  const interval = Math.trunc(intervalS);
  if (interval <= 0) {
    throw new Error('interval_s must be a positive integer');
  }
  if (activeWindowS === null) {
    return false;
  }
  const window = Math.trunc(activeWindowS);
  if (window <= 0) {
    throw new Error('active_window_s must be a positive integer');
  }
  return completed >= window && (completed - window) % interval === 0;
}

export function latestWindow<T>(rows: readonly T[], windowS: number): T[] {
  const window = Math.trunc(windowS);
  if (window <= 0) {
    throw new Error('window_s must be positive');
  }
  if (rows.length < window) {
    return [];
  }
  return rows.slice(-window);
}

export function modelToRunAt(
  completedSeconds: number,
  windowsS: readonly number[],
  intervalS: number = 10
): number | null {
  const active = selectActiveWindow(completedSeconds, windowsS);
  return activeModelDue(completedSeconds, active, intervalS) ? active : null;
}
