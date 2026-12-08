import {
  COLUMN_ALIASES,
  FEATURE_KEYS,
  FEATURES,
  type FeatureKey,
} from './settings.ts';

export class DataFileError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'DataFileError';
  }
}

export interface ParsedCsv {
  columns: string[];
  rows: Record<string, string>[];
}

export interface PreparedRow {
  elapsed_s: number;
  power_draw_w: number;
  util_gpu_pct: number;
  util_mem_pct: number;
  mem_used_mib: number;
  mem_free_mib: number;
  temp_gpu_c: number;
  temp_mem_c: number;
}

export interface PreparedJob {
  rows: PreparedRow[];
  duration_s: number;
  original_rows: number;
  source_interval_s: number;
  time_source: string;
  dropped_rows: number;
  filled_seconds: number;
  mapping: Record<FeatureKey, string>;
  power_min_w: number;
  power_max_w: number;
}

function decodeCsvBytes(raw: ArrayBuffer): string {
  const bytes = new Uint8Array(raw);
  if (bytes.length === 0) {
    throw new DataFileError('The uploaded CSV has no data rows.');
  }
  // Reject binary OLE2 (.xls) or ZIP (.xlsx) files.
  if (
    (bytes.length >= 4 &&
      bytes[0] === 0xd0 &&
      bytes[1] === 0xcf &&
      bytes[2] === 0x11 &&
      bytes[3] === 0xe0) ||
    (bytes.length >= 4 &&
      bytes[0] === 0x50 &&
      bytes[1] === 0x4b &&
      bytes[2] === 0x03 &&
      bytes[3] === 0x04)
  ) {
    throw new DataFileError(
      'This file could not be read as CSV. Upload the CSV export, not an Excel workbook.'
    );
  }

  for (const enc of ['utf-8', 'windows-1252', 'iso-8859-1']) {
    try {
      const decoder = new TextDecoder(enc, { fatal: true });
      let text = decoder.decode(bytes);
      if (text.startsWith('\ufeff')) {
        text = text.slice(1);
      }
      return text;
    } catch {
      // Try next encoding
    }
  }
  throw new DataFileError('Could not decode CSV file.');
}

function parseCsvRows(text: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let field = '';
  let inQuotes = false;

  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (inQuotes) {
      if (ch === '"') {
        if (i + 1 < text.length && text[i + 1] === '"') {
          field += '"';
          i++;
        } else {
          inQuotes = false;
        }
      } else {
        field += ch;
      }
    } else if (ch === '"') {
      inQuotes = true;
    } else if (ch === ',') {
      row.push(field);
      field = '';
    } else if (ch === '\r') {
      if (i + 1 < text.length && text[i + 1] === '\n') {
        i++;
      }
      row.push(field);
      field = '';
      if (row.some((cell) => cell.trim() !== '')) {
        rows.push(row);
      }
      row = [];
    } else if (ch === '\n') {
      row.push(field);
      field = '';
      if (row.some((cell) => cell.trim() !== '')) {
        rows.push(row);
      }
      row = [];
    } else {
      field += ch;
    }
  }
  row.push(field);
  if (row.some((cell) => cell.trim() !== '')) {
    rows.push(row);
  }
  if (inQuotes) {
    throw new DataFileError(
      'This file could not be read as CSV. Upload the CSV export, not an Excel workbook.'
    );
  }
  return rows;
}

export function readCsvBytes(raw: ArrayBuffer): ParsedCsv {
  const text = decodeCsvBytes(raw);
  const grid = parseCsvRows(text);
  if (grid.length < 2) {
    throw new DataFileError('The uploaded CSV has no data rows.');
  }
  const rawHeaders = grid[0].map((h) => h.replace(/\ufeff/g, ''));
  // Disambiguate duplicate header names like pandas does
  const counts = new Map<string, number>();
  const columns = rawHeaders.map((h) => {
    const n = counts.get(h) ?? 0;
    counts.set(h, n + 1);
    return n === 0 ? h : `${h}.${n}`;
  });

  const rows: Record<string, string>[] = [];
  for (let r = 1; r < grid.length; r++) {
    const cells = grid[r];
    const obj: Record<string, string> = {};
    for (let c = 0; c < columns.length; c++) {
      obj[columns[c]] = c < cells.length ? cells[c] : '';
    }
    rows.push(obj);
  }
  if (rows.length === 0) {
    throw new DataFileError('The uploaded CSV has no data rows.');
  }
  return { columns, rows };
}

function norm(value: string): string {
  return String(value)
    .replace(/\ufeff/g, '')
    .trim()
    .toLowerCase()
    .replace(/µ/g, 'u')
    .replace(/\s+/g, ' ');
}

export function autoMapColumns(
  columns: readonly string[]
): Record<FeatureKey, string | null> {
  const original = new Map<string, string>();
  for (const col of columns) {
    original.set(norm(col), col);
  }
  const mapping = {} as Record<FeatureKey, string | null>;
  for (const key of FEATURE_KEYS) {
    let found: string | null = null;
    for (const alias of COLUMN_ALIASES[key]) {
      const match = original.get(norm(alias));
      if (match !== undefined) {
        found = match;
        break;
      }
    }
    mapping[key] = found;
  }
  return mapping;
}

const NUMERIC_RE = /^\s*([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)/;

function parseNumericValue(raw: string | undefined): number {
  if (raw === undefined || raw === null) return Number.NaN;
  const cleaned = String(raw).trim().replace(/,/g, '');
  if (!cleaned) return Number.NaN;
  const match = NUMERIC_RE.exec(cleaned);
  if (!match) return Number.NaN;
  const num = Number(match[1]);
  return Number.isFinite(num) ? num : Number.NaN;
}

function median(values: number[]): number {
  if (values.length === 0) return Number.NaN;
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 1
    ? sorted[mid]
    : (sorted[mid - 1] + sorted[mid]) / 2;
}

function positiveDiffMedian(values: number[]): number | null {
  const diffs: number[] = [];
  for (let i = 1; i < values.length; i++) {
    const a = values[i - 1];
    const b = values[i];
    if (Number.isFinite(a) && Number.isFinite(b)) {
      const d = Math.abs(b - a);
      if (d > 0) diffs.push(d);
    }
  }
  return diffs.length > 0 ? median(diffs) : null;
}

function parseDateTimeMs(raw: string, dayFirst = false): number {
  const s = raw.trim();
  if (!s) return Number.NaN;
  if (dayFirst) {
    // Handle DD.MM.YYYY HH:MM:SS(.fff) or DD/MM/YYYY HH:MM:SS(.fff)
    const m =
      /^(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})\s+(\d{1,2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?/.exec(
        s
      );
    if (m) {
      const day = Number(m[1]);
      const month = Number(m[2]) - 1;
      let year = Number(m[3]);
      if (year < 100) year += 2000;
      const hour = Number(m[4]);
      const min = Number(m[5]);
      const sec = m[6] ? Number(m[6]) : 0;
      const ms = m[7] ? Number(m[7].padEnd(3, '0').slice(0, 3)) : 0;
      return Date.UTC(year, month, day, hour, min, sec, ms);
    }
  }
  // Standard ISO / YYYY/MM/DD HH:MM:SS.fff
  const normalized = s.replace(/^(\d{4})\/(\d{2})\/(\d{2})/, '$1-$2-$3');
  const t = Date.parse(normalized);
  return Number.isFinite(t) ? t : Number.NaN;
}

function parseNumericTimeColumn(values: string[]): number[] | null {
  const nums = values.map((v) => {
    const trimmed = v.trim();
    if (!trimmed) return Number.NaN;
    const n = Number(trimmed);
    return Number.isFinite(n) ? n : Number.NaN;
  });
  const finiteNums = nums.filter(Number.isFinite);
  if (finiteNums.length >= 2 && new Set(finiteNums).size >= 2) {
    const med = positiveDiffMedian(nums) ?? 0;
    const scale = med > 100_000 ? 1_000_000.0 : med > 100 ? 1_000.0 : 1.0;
    const first = finiteNums[0];
    return nums.map((x) => (Number.isFinite(x) ? (x - first) / scale : Number.NaN));
  }

  const parsed = values.map((v) => parseDateTimeMs(v, false));
  const finiteParsed = parsed.filter(Number.isFinite);
  if (finiteParsed.length >= 2 && new Set(finiteParsed).size >= 2) {
    const first = finiteParsed[0];
    return parsed.map((t) => (Number.isFinite(t) ? (t - first) / 1000.0 : Number.NaN));
  }
  return null;
}

export function detectElapsedSeconds(
  csv: ParsedCsv,
  fallbackIntervalS: number = 1.0
): { seconds: number[]; timeSource: string; sourceIntervalS: number } {
  const colSet = new Set(csv.columns);

  for (const col of ['job_runtime_sec', 'elapsed_s', 'elapsed_seconds', 'runtime_sec']) {
    if (colSet.has(col)) {
      const vals = csv.rows.map((r) => parseNumericValue(r[col]));
      const finite = vals.filter(Number.isFinite);
      if (finite.length >= 2 && new Set(finite).size >= 2) {
        const first = finite[0];
        const shifted = vals.map((v) => (Number.isFinite(v) ? v - first : Number.NaN));
        const med = positiveDiffMedian(shifted);
        return {
          seconds: shifted,
          timeSource: col,
          sourceIntervalS: med ?? fallbackIntervalS,
        };
      }
    }
  }

  for (const col of ['timestamp', 'time_stamp', 'datetime', 'date_time']) {
    if (colSet.has(col)) {
      const vals = parseNumericTimeColumn(csv.rows.map((r) => r[col] ?? ''));
      if (vals !== null) {
        const med = positiveDiffMedian(vals);
        return {
          seconds: vals,
          timeSource: col,
          sourceIntervalS: med ?? fallbackIntervalS,
        };
      }
    }
  }

  if (colSet.has('Date') && colSet.has('Time')) {
    const stamps = csv.rows.map((r) =>
      parseDateTimeMs(`${(r['Date'] ?? '').trim()} ${(r['Time'] ?? '').trim()}`, true)
    );
    const finite = stamps.filter(Number.isFinite);
    if (finite.length >= 2) {
      const first = finite[0];
      const secs = stamps.map((t) =>
        Number.isFinite(t) ? (t - first) / 1000.0 : Number.NaN
      );
      const med = positiveDiffMedian(secs);
      return {
        seconds: secs,
        timeSource: 'Date + Time',
        sourceIntervalS: med ?? fallbackIntervalS,
      };
    }
  }

  if (!Number.isFinite(fallbackIntervalS) || fallbackIntervalS <= 0) {
    throw new DataFileError('Sampling interval must be greater than zero seconds.');
  }
  const secs = csv.rows.map((_, i) => i * fallbackIntervalS);
  return {
    seconds: secs,
    timeSource: 'row order (manual interval)',
    sourceIntervalS: fallbackIntervalS,
  };
}

function interpolateSeries(arr: number[], limit?: number): number[] {
  const out = [...arr];
  const n = out.length;

  // Linear interpolation across interior NaN gaps
  let i = 0;
  while (i < n) {
    if (Number.isFinite(out[i])) {
      i++;
      continue;
    }
    const start = i;
    while (i < n && !Number.isFinite(out[i])) i++;
    const end = i; // first finite after gap, or n
    const prevIdx = start - 1;
    const nextIdx = end < n ? end : -1;

    if (prevIdx >= 0 && nextIdx >= 0) {
      const gapLen = end - start;
      const fillCount = limit !== undefined ? Math.min(limit, gapLen) : gapLen;
      const v0 = out[prevIdx];
      const v1 = out[nextIdx];
      const span = nextIdx - prevIdx;
      for (let k = 0; k < fillCount; k++) {
        const idx = start + k;
        out[idx] = v0 + ((v1 - v0) * (idx - prevIdx)) / span;
      }
    }
  }

  // Forward fill then backward fill
  let lastValid = Number.NaN;
  for (let idx = 0; idx < n; idx++) {
    if (Number.isFinite(out[idx])) {
      lastValid = out[idx];
    } else if (Number.isFinite(lastValid)) {
      out[idx] = lastValid;
    }
  }
  lastValid = Number.NaN;
  for (let idx = n - 1; idx >= 0; idx--) {
    if (Number.isFinite(out[idx])) {
      lastValid = out[idx];
    } else if (Number.isFinite(lastValid)) {
      out[idx] = lastValid;
    }
  }
  return out;
}

export function prepareJob(
  csv: ParsedCsv,
  mapping: Record<FeatureKey, string | null>,
  fallbackIntervalS: number = 1.0
): PreparedJob {
  const colSet = new Set(csv.columns);
  const missing = FEATURE_KEYS.filter(
    (key) => !mapping[key] || !colSet.has(mapping[key]!)
  );
  if (missing.length > 0) {
    const labels = FEATURES.filter((f) => missing.includes(f.key)).map(
      (f) => f.label
    );
    throw new DataFileError('Map all seven model inputs. Missing: ' + labels.join(', '));
  }

  const { seconds, timeSource, sourceIntervalS } = detectElapsedSeconds(
    csv,
    fallbackIntervalS
  );

  interface RawRecord {
    elapsed_s: number;
    values: Record<FeatureKey, number>;
    origIndex: number;
  }

  const validRecords: RawRecord[] = [];
  let droppedRows = 0;
  for (let i = 0; i < csv.rows.length; i++) {
    const row = csv.rows[i];
    const elapsed = seconds[i];
    const values = {} as Record<FeatureKey, number>;
    let anyFeatureValid = false;
    for (const key of FEATURE_KEYS) {
      const val = parseNumericValue(row[mapping[key]!]);
      values[key] = val;
      if (Number.isFinite(val)) anyFeatureValid = true;
    }
    if (Number.isFinite(elapsed) && anyFeatureValid) {
      validRecords.push({ elapsed_s: elapsed, values, origIndex: i });
    } else {
      droppedRows++;
    }
  }

  if (validRecords.length === 0) {
    throw new DataFileError(
      'No usable telemetry rows were found after reading the selected columns.'
    );
  }

  for (const spec of FEATURES) {
    const count = validRecords.reduce(
      (acc, rec) => acc + (Number.isFinite(rec.values[spec.key]) ? 1 : 0),
      0
    );
    if (count === 0) {
      throw new DataFileError(
        `The selected column for ${spec.label} contains no numeric readings.`
      );
    }
  }

  // Stable sort by elapsed_s
  validRecords.sort((a, b) => a.elapsed_s - b.elapsed_s || a.origIndex - b.origIndex);
  const t0 = validRecords[0].elapsed_s;
  for (const rec of validRecords) {
    rec.elapsed_s -= t0;
  }

  // Fill short gaps + ffill/bfill per feature
  for (const key of FEATURE_KEYS) {
    const filled = interpolateSeries(
      validRecords.map((r) => r.values[key]),
      5
    );
    for (let i = 0; i < validRecords.length; i++) {
      if (!Number.isFinite(filled[i])) {
        throw new DataFileError(
          'One or more required model features have no valid values. Check the CSV mapping.'
        );
      }
      validRecords[i].values[key] = filled[i];
    }
  }

  // Domain validation
  for (const rec of validRecords) {
    const v = rec.values;
    if (v.power_draw_w < 0 || v.mem_used_mib < 0 || v.mem_free_mib < 0) {
      throw new DataFileError('Power and memory values must not be negative.');
    }
    if (v.util_gpu_pct < 0 || v.util_gpu_pct > 100) {
      throw new DataFileError('util_gpu_pct contains values outside 0–100%.');
    }
    if (v.util_mem_pct < 0 || v.util_mem_pct > 100) {
      throw new DataFileError('util_mem_pct contains values outside 0–100%.');
    }
    if (v.temp_gpu_c < -20 || v.temp_gpu_c > 125) {
      throw new DataFileError('GPU temperature contains values outside -20–125 °C.');
    }
    if (v.temp_mem_c < -20 || v.temp_mem_c > 150) {
      throw new DataFileError(
        'GPU memory temperature contains values outside -20–150 °C.'
      );
    }
  }

  // Aggregate into 1-second bins
  const binSums = new Map<number, { count: number; sums: Record<FeatureKey, number> }>();
  let lastSecond = 0;
  for (const rec of validRecords) {
    const sec = Math.floor(rec.elapsed_s + 1e-9);
    if (sec > lastSecond) lastSecond = sec;
    let entry = binSums.get(sec);
    if (!entry) {
      entry = {
        count: 0,
        sums: {
          power_draw_w: 0,
          util_gpu_pct: 0,
          util_mem_pct: 0,
          mem_used_mib: 0,
          mem_free_mib: 0,
          temp_gpu_c: 0,
          temp_mem_c: 0,
        },
      };
      binSums.set(sec, entry);
    }
    entry.count++;
    for (const key of FEATURE_KEYS) {
      entry.sums[key] += rec.values[key];
    }
  }

  const totalSeconds = lastSecond + 1;
  let filledSeconds = 0;
  const columnsBySecond: Record<FeatureKey, number[]> = {
    power_draw_w: new Array(totalSeconds),
    util_gpu_pct: new Array(totalSeconds),
    util_mem_pct: new Array(totalSeconds),
    mem_used_mib: new Array(totalSeconds),
    mem_free_mib: new Array(totalSeconds),
    temp_gpu_c: new Array(totalSeconds),
    temp_mem_c: new Array(totalSeconds),
  };

  for (let sec = 0; sec < totalSeconds; sec++) {
    const entry = binSums.get(sec);
    if (!entry) {
      filledSeconds++;
      for (const key of FEATURE_KEYS) {
        columnsBySecond[key][sec] = Number.NaN;
      }
    } else {
      for (const key of FEATURE_KEYS) {
        columnsBySecond[key][sec] = entry.sums[key] / entry.count;
      }
    }
  }

  for (const key of FEATURE_KEYS) {
    columnsBySecond[key] = interpolateSeries(columnsBySecond[key]);
    if (columnsBySecond[key].some((v) => !Number.isFinite(v))) {
      throw new DataFileError(
        'Could not prepare complete one-second telemetry windows.'
      );
    }
  }

  const rows: PreparedRow[] = new Array(totalSeconds);
  let powerMin = Infinity;
  let powerMax = -Infinity;
  for (let sec = 0; sec < totalSeconds; sec++) {
    const power = columnsBySecond.power_draw_w[sec];
    if (power < powerMin) powerMin = power;
    if (power > powerMax) powerMax = power;
    rows[sec] = {
      elapsed_s: sec,
      power_draw_w: power,
      util_gpu_pct: columnsBySecond.util_gpu_pct[sec],
      util_mem_pct: columnsBySecond.util_mem_pct[sec],
      mem_used_mib: columnsBySecond.mem_used_mib[sec],
      mem_free_mib: columnsBySecond.mem_free_mib[sec],
      temp_gpu_c: columnsBySecond.temp_gpu_c[sec],
      temp_mem_c: columnsBySecond.temp_mem_c[sec],
    };
  }

  const cleanMapping = {} as Record<FeatureKey, string>;
  for (const key of FEATURE_KEYS) {
    cleanMapping[key] = String(mapping[key]);
  }

  return {
    rows,
    duration_s: rows.length,
    original_rows: csv.rows.length,
    source_interval_s:
      sourceIntervalS && Number.isFinite(sourceIntervalS)
        ? sourceIntervalS
        : fallbackIntervalS,
    time_source: timeSource,
    dropped_rows: droppedRows,
    filled_seconds: filledSeconds,
    mapping: cleanMapping,
    power_min_w: powerMin,
    power_max_w: powerMax,
  };
}
