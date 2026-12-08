import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ChevronDown, ChevronRight, Upload } from 'lucide-react';
import {
  BAUD_RATE,
  FAULT_STATES,
  FEATURE_KEYS,
  FEATURES,
  FIRMWARE_PROTOCOL,
  HEATER_MAX_PWM_PCT,
  HEATER_MAX_SAFE_POWER_W,
  PREDICTION_INTERVAL_S,
  RIG_SOFTWARE_CUTOFF_C,
  WINDOWS_S,
  type FeatureKey,
} from './lib/settings.ts';
import {
  autoMapColumns,
  prepareJob,
  readCsvBytes,
  type ParsedCsv,
  type PreparedJob,
} from './lib/dataPipeline.ts';
import { heaterCommandFromGpuPower } from './lib/powerMapping.ts';
import {
  latestWindow,
  modelToRunAt,
  selectActiveWindow,
} from './lib/predictionSchedule.ts';
import {
  canClearRecoveredFault,
  type TelemetryPacket,
} from './lib/safetyPolicy.ts';
import {
  SerialDeviceLink,
  type SerialLinkSnapshot,
} from './lib/serialLink.ts';
import {
  Esp32TelemetryCharts,
  GpuComparisonChart,
  type ReplayHistoryPoint,
  type TelemetryHistoryPoint,
} from './components/Charts.tsx';

interface PredictionRecord {
  elapsed_s: number;
  model_window_s: number;
  window_start_s: number;
  window_end_s: number;
  input_range: string;
  input_rows: number;
  predicted_peak_gpu_c: number;
  inference_ms: number;
  model: string;
  prediction_at: string;
  input_data: string;
  predicted_gpu_peak: string;
  feature_summary: Record<string, number>;
}

function MetricCard({ label, value }: { label: string; value: string }) {
  return (
    <div className="eco-metric">
      <div className="eco-metric-label">{label}</div>
      <div className="eco-metric-value">{value}</div>
    </div>
  );
}

async function sha256Hex(buffer: ArrayBuffer): Promise<string> {
  if (typeof crypto !== 'undefined' && crypto.subtle) {
    const hashBuf = await crypto.subtle.digest('SHA-256', buffer);
    return Array.from(new Uint8Array(hashBuf))
      .map((b) => b.toString(16).padStart(2, '0'))
      .join('');
  }
  // Simple fallback if SubtleCrypto is unavailable in non-secure context
  const view = new Uint8Array(buffer);
  let h = 2166136261;
  for (let i = 0; i < view.length; i++) {
    h ^= view[i];
    h = Math.imul(h, 16777619);
  }
  return `${view.length}-${(h >>> 0).toString(16)}`;
}

export default function App() {
  const linkRef = useRef<SerialDeviceLink | null>(null);
  if (!linkRef.current) {
    linkRef.current = new SerialDeviceLink();
  }
  const link = linkRef.current;

  // Hardware link state
  const [ports, setPorts] = useState<string[]>([]);
  const [selectedPort, setSelectedPort] = useState<string>('No COM port detected');
  const [linkSnap, setLinkSnap] = useState<SerialLinkSnapshot>(() => link.snapshot());
  const [connectMessage, setConnectMessage] = useState<string | null>(null);
  const [connectError, setConnectError] = useState<string | null>(null);
  const [deviceArmed, setDeviceArmed] = useState(false);
  const [safetyConfirmed, setSafetyConfirmed] = useState(false);
  const [lastCommandSeq, setLastCommandSeq] = useState<number | null>(null);
  const [telemetryHistory, setTelemetryHistory] = useState<TelemetryHistoryPoint[]>([]);
  const [packetExpanded, setPacketExpanded] = useState(false);

  const telemetryFirstRxRef = useRef<number | null>(null);
  const lastTelemetryRxRef = useRef<number | null>(null);

  // CSV & job state
  const [uploadHash, setUploadHash] = useState<string | null>(null);
  const [rawCsv, setRawCsv] = useState<ParsedCsv | null>(null);
  const [rawName, setRawName] = useState<string | null>(null);
  const [columnMapping, setColumnMapping] = useState<Record<FeatureKey, string | null>>({
    power_draw_w: null,
    util_gpu_pct: null,
    util_mem_pct: null,
    mem_used_mib: null,
    mem_free_mib: null,
    temp_gpu_c: null,
    temp_mem_c: null,
  });
  const [fallbackInterval, setFallbackInterval] = useState<number>(1.0);
  const [mappingExpanded, setMappingExpanded] = useState(false);
  const [csvError, setCsvError] = useState<string | null>(null);
  const [prepareSuccess, setPrepareSuccess] = useState<string | null>(null);
  const [preparing, setPreparing] = useState(false);
  const [preparedJob, setPreparedJob] = useState<PreparedJob | null>(null);

  // Replay runtime state
  const [running, setRunning] = useState(false);
  const [rowIndex, setRowIndex] = useState(0);
  const [latestRow, setLatestRow] = useState<ReplayHistoryPoint | null>(null);
  const [replayHistory, setReplayHistory] = useState<ReplayHistoryPoint[]>([]);
  const [predictionHistory, setPredictionHistory] = useState<PredictionRecord[]>([]);
  const [lastError, setLastError] = useState<string | null>(null);

  // Mutable refs for 1 Hz replay engine so sequential ticks stay atomic and race-free
  const runningRef = useRef(false);
  const tickingRef = useRef(false);
  const deviceArmedRef = useRef(false);
  const preparedJobRef = useRef<PreparedJob | null>(null);
  const rowIndexRef = useRef(0);
  const bufferRef = useRef<Record<FeatureKey, number>[]>([]);
  const activeModelWindowRef = useRef<number | null>(null);
  const latestPredictionRef = useRef<number | null>(null);
  const latestPredictionWindowRef = useRef<number | null>(null);
  const latestPredictionModelRef = useRef<string | null>(null);
  const latestPredictionElapsedRef = useRef<number | null>(null);
  const latestPredictionInputStartRef = useRef<number | null>(null);
  const latestPredictionInputEndRef = useRef<number | null>(null);

  useEffect(() => {
    runningRef.current = running;
  }, [running]);

  useEffect(() => {
    deviceArmedRef.current = deviceArmed;
  }, [deviceArmed]);

  useEffect(() => {
    preparedJobRef.current = preparedJob;
  }, [preparedJob]);

  const recordTelemetrySample = useCallback((telem: TelemetryPacket | null) => {
    if (!telem || typeof telem._received_monotonic !== 'number') return;
    const received = telem._received_monotonic;
    if (received === lastTelemetryRxRef.current) return;
    if (telemetryFirstRxRef.current === null) {
      telemetryFirstRxRef.current = received;
    }
    lastTelemetryRxRef.current = received;
    const sample: TelemetryHistoryPoint = {
      elapsed_s: Math.round((received - telemetryFirstRxRef.current) * 100) / 100,
      sensor_temp_c: telem.sensor_temp_c ?? null,
      fan_pwm_applied_pct: telem.fan_pwm_applied_pct ?? null,
      heater_pwm_applied_pct: telem.heater_pwm_applied_pct ?? null,
      heater_power_est_w: telem.heater_power_est_w ?? null,
      fan_rpm: telem.fan_rpm ?? null,
      tier: telem.tier ?? null,
      safety_state: telem.safety_state ?? null,
    };
    setTelemetryHistory((prev) => [...prev.slice(-1799), sample]);
  }, []);

  const stopDeviceLocally = useCallback(() => {
    deviceArmedRef.current = false;
    setDeviceArmed(false);
    link.suspendHeartbeat();
  }, [link]);

  const disarmDevice = useCallback(async () => {
    deviceArmedRef.current = false;
    setDeviceArmed(false);
    if (!link.connected || !link.ready) return;
    try {
      const sent = await link.sendDisarm();
      if (sent === null) {
        setLastError(
          'The ESP32 disarm command was not confirmed as sent. Do not assume the hardware is disarmed; check the live telemetry and USB connection.'
        );
      } else {
        setLastCommandSeq(sent.seq);
        setLastError(null);
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      setLastError(`Could not send ESP32 disarm command: ${msg}`);
    }
  }, [link]);

  const resetReplay = useCallback(() => {
    void disarmDevice();
    runningRef.current = false;
    setRunning(false);
    rowIndexRef.current = 0;
    setRowIndex(0);
    bufferRef.current = [];
    activeModelWindowRef.current = null;
    latestPredictionRef.current = null;
    latestPredictionWindowRef.current = null;
    latestPredictionModelRef.current = null;
    latestPredictionElapsedRef.current = null;
    latestPredictionInputStartRef.current = null;
    latestPredictionInputEndRef.current = null;
    setReplayHistory([]);
    setPredictionHistory([]);
    setTelemetryHistory([]);
    telemetryFirstRxRef.current = null;
    lastTelemetryRxRef.current = null;
    setLastCommandSeq(null);
    setLatestRow(null);
    setLastError(null);
  }, [disarmDevice]);

  // 250ms hardware link refresh loop (matching @st.fragment(run_every=0.25))
  useEffect(() => {
    let active = true;
    const pollDevice = async () => {
      const detected = await link.listPorts();
      if (!active) return;
      setPorts(detected);
      const options =
        detected.length > 0
          ? detected
          : SerialDeviceLink.isWebSerialSupported()
            ? ['Select USB / COM port…']
            : ['No COM port detected'];
      setSelectedPort((prev) => (options.includes(prev) ? prev : options[0]));

      if (!link.connected || !link.ready) {
        if (deviceArmedRef.current) {
          deviceArmedRef.current = false;
          setDeviceArmed(false);
        }
        link.suspendHeartbeat();
      }
      const snap = link.snapshot();
      setLinkSnap(snap);
      recordTelemetrySample(snap.telemetry);
    };

    void pollDevice();
    const timer = setInterval(() => {
      void pollDevice();
    }, 250);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [link, recordTelemetrySample]);

  // Close serial link cleanly on page unmount
  useEffect(() => {
    return () => {
      void link.close();
    };
  }, [link]);

  // Core 1-second replay tick (matching run_one_second() in app.py)
  const runOneSecond = useCallback(async () => {
    if (tickingRef.current) return;
    const job = preparedJobRef.current;
    if (!job || !runningRef.current) return;
    const idx = rowIndexRef.current;
    if (idx >= job.rows.length) {
      runningRef.current = false;
      setRunning(false);
      await disarmDevice();
      return;
    }

    tickingRef.current = true;
    try {
      const row = job.rows[idx];
      const elapsed = row.elapsed_s;
      const featureRow = {} as Record<FeatureKey, number>;
      for (const k of FEATURE_KEYS) {
        featureRow[k] = row[k];
      }
      const maxWindow = WINDOWS_S[WINDOWS_S.length - 1];
      bufferRef.current = [...bufferRef.current, featureRow].slice(-maxWindow);
      const completedSeconds = idx + 1;

      const supportedWindows = WINDOWS_S.filter((w) => w <= job.duration_s);
      let activeWindow = selectActiveWindow(completedSeconds, supportedWindows);
      const previousActiveWindow = activeModelWindowRef.current;

      if (activeWindow !== previousActiveWindow) {
        activeModelWindowRef.current = activeWindow;
        latestPredictionRef.current = null;
        latestPredictionWindowRef.current = activeWindow;
        latestPredictionModelRef.current =
          activeWindow !== null ? `${activeWindow}s XGBoost` : null;
        latestPredictionElapsedRef.current = null;
        latestPredictionInputStartRef.current = null;
        latestPredictionInputEndRef.current = null;
      }

      let predictionUpdated = false;
      const modelWindowToRun = modelToRunAt(
        completedSeconds,
        supportedWindows,
        PREDICTION_INTERVAL_S
      );

      if (modelWindowToRun !== null) {
        activeWindow = modelWindowToRun;
        const windowRows = latestWindow(bufferRef.current, activeWindow);
        if (windowRows.length !== activeWindow) {
          latestPredictionRef.current = null;
          setLastError(
            `${activeWindow}s model requires ${activeWindow} recent one-second rows; only ${windowRows.length} are available.`
          );
        } else {
          try {
            const resp = await fetch('/api/predict', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({
                window_s: activeWindow,
                rows: windowRows,
              }),
            });
            const data = await resp.json();
            if (!resp.ok) {
              throw new Error(data?.error || `HTTP ${resp.status}`);
            }
            const prediction = Number(data.prediction);
            const inferenceMs = Number(data.inference_ms ?? 0);
            const featureSummary = (data.feature_summary ?? {}) as Record<string, number>;
            const inputStart = completedSeconds - activeWindow + 1;
            const inputEnd = completedSeconds;

            const record: PredictionRecord = {
              elapsed_s: completedSeconds,
              model_window_s: activeWindow,
              window_start_s: inputStart,
              window_end_s: inputEnd,
              input_range: `${inputStart}–${inputEnd} s`,
              input_rows: windowRows.length,
              predicted_peak_gpu_c: prediction,
              inference_ms: inferenceMs,
              model: `${activeWindow}s XGBoost (active)`,
              prediction_at: `${completedSeconds} s`,
              input_data: `${inputStart}–${inputEnd} s`,
              predicted_gpu_peak: `${prediction.toFixed(2)} °C`,
              feature_summary: featureSummary,
            };

            latestPredictionRef.current = prediction;
            latestPredictionWindowRef.current = activeWindow;
            latestPredictionModelRef.current = `${activeWindow}s XGBoost`;
            latestPredictionElapsedRef.current = completedSeconds;
            latestPredictionInputStartRef.current = inputStart;
            latestPredictionInputEndRef.current = inputEnd;
            setPredictionHistory((prev) => [...prev.slice(-49999), record]);
            setLastError(null);
            predictionUpdated = true;
          } catch (err) {
            const msg = err instanceof Error ? err.message : String(err);
            latestPredictionRef.current = null;
            latestPredictionElapsedRef.current = null;
            latestPredictionInputStartRef.current = null;
            latestPredictionInputEndRef.current = null;
            setLastError(
              `Active ${activeWindow}s model failed at ${completedSeconds}s: ${msg}`
            );
          }
        }
      }

      let activePrediction = latestPredictionRef.current;
      const activePredictionWindow = activeModelWindowRef.current;
      const activePredictionElapsed = latestPredictionElapsedRef.current;
      const activePredictionAge =
        activePredictionElapsed !== null
          ? completedSeconds - activePredictionElapsed
          : null;

      let activePredictionMode = 'exclusive_rolling_window';
      if (activePrediction === null) {
        activePredictionMode =
          activeWindow !== null ? 'prediction_stale_failsafe' : 'waiting_for_first_model';
      } else if (
        activePredictionAge !== null &&
        activePredictionAge > 2 * PREDICTION_INTERVAL_S
      ) {
        activePrediction = null;
        activePredictionMode = 'prediction_stale_failsafe';
      }

      const powerCmd = heaterCommandFromGpuPower(
        row.power_draw_w,
        job.power_min_w,
        job.power_max_w
      );

      const priorTelem =
        link.connected && link.ready ? link.getTelemetry() : null;
      let hardwareBlocked = false;
      const telemetryDegraded = Boolean(
        link.connected && link.ready && priorTelem === null
      );
      const sensorDegraded = Boolean(priorTelem && priorTelem.sensor_degraded);

      if (link.connected && link.ready && priorTelem !== null) {
        if (
          (priorTelem.safety_state && FAULT_STATES.has(priorTelem.safety_state)) ||
          !priorTelem.sensor_ok ||
          Boolean(priorTelem.requires_rearm)
        ) {
          stopDeviceLocally();
          hardwareBlocked = true;
        }
      }

      let sentCmd = null;
      if (link.connected && link.ready && !hardwareBlocked) {
        const heaterCommandPct =
          telemetryDegraded || sensorDegraded ? 0.0 : powerCmd.heater_pwm_pct;
        sentCmd = await link.sendCommand({
          elapsedS: elapsed,
          gpuPowerW: row.power_draw_w,
          heaterPwmPct: heaterCommandPct,
          predictedPeakGpuC: activePrediction,
          predictionWindowS: activePredictionWindow,
          armed: deviceArmedRef.current,
          predictionMode: activePredictionMode,
        });
        if (sentCmd === null) {
          stopDeviceLocally();
          hardwareBlocked = true;
          setLastError(
            'Serial command could not be sent. ESP32 watchdog will place outputs in the safe state.'
          );
        } else {
          setLastCommandSeq(sentCmd.seq);
        }
      }

      const nextRowPoint: ReplayHistoryPoint = {
        elapsed_s: completedSeconds,
        gpu_power_w: row.power_draw_w,
        current_gpu_temp_c: row.temp_gpu_c,
        heater_pwm_pct: powerCmd.heater_pwm_pct,
        heater_pwm_sent_pct: sentCmd ? sentCmd.heater_pwm_pct : 0.0,
        heater_target_w: powerCmd.heater_target_w,
        predicted_peak_gpu_c: activePrediction,
        prediction_window_s: activePredictionWindow,
        prediction_model: latestPredictionModelRef.current,
        prediction_input_start_s: latestPredictionInputStartRef.current,
        prediction_input_end_s: latestPredictionInputEndRef.current,
        prediction_mode: activePredictionMode,
        prediction_age_s: activePredictionAge,
        prediction_updated: predictionUpdated,
        active_model_due: modelWindowToRun !== null,
        command_sent: sentCmd !== null,
        command_seq: sentCmd ? sentCmd.seq : null,
        telemetry_degraded: telemetryDegraded,
        sensor_degraded: sensorDegraded,
      };

      rowIndexRef.current = idx + 1;
      setRowIndex(idx + 1);
      setLatestRow(nextRowPoint);
      setReplayHistory((prev) => [...prev.slice(-19999), nextRowPoint]);

      const telemAfter =
        link.connected && link.ready ? link.getTelemetry() : null;
      if (
        telemAfter &&
        ((telemAfter.safety_state && FAULT_STATES.has(telemAfter.safety_state)) ||
          !telemAfter.sensor_ok ||
          Boolean(telemAfter.requires_rearm))
      ) {
        stopDeviceLocally();
        hardwareBlocked = true;
      }

      if (rowIndexRef.current >= job.rows.length) {
        runningRef.current = false;
        setRunning(false);
        if (hardwareBlocked) {
          stopDeviceLocally();
        } else {
          await disarmDevice();
        }
      }
    } finally {
      tickingRef.current = false;
    }
  }, [disarmDevice, link, stopDeviceLocally]);

  // 1 Hz replay timer (matching @st.fragment(run_every=1.0))
  useEffect(() => {
    if (!running || !preparedJob) return;
    void runOneSecond();
    const timer = setInterval(() => {
      void runOneSecond();
    }, 1000);
    return () => clearInterval(timer);
  }, [running, preparedJob, runOneSecond]);

  const handleConnect = async () => {
    setConnectError(null);
    setConnectMessage(null);
    try {
      deviceArmedRef.current = false;
      setDeviceArmed(false);
      setSafetyConfirmed(false);
      await link.connect(selectedPort, BAUD_RATE);
      setLastCommandSeq(null);
      setConnectMessage(
        `Opened ${link.port ?? selectedPort}. Waiting for protocol v${FIRMWARE_PROTOCOL} hello and telemetry…`
      );
      setLinkSnap(link.snapshot());
    } catch (err) {
      setConnectError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleDisconnect = async () => {
    setConnectMessage(null);
    setConnectError(null);
    await disarmDevice();
    await link.close();
    deviceArmedRef.current = false;
    setDeviceArmed(false);
    setSafetyConfirmed(false);
    setLinkSnap(link.snapshot());
  };

  const handleFileUpload = async (file: File | null) => {
    if (!file) return;
    setCsvError(null);
    setPrepareSuccess(null);
    try {
      const buf = await file.arrayBuffer();
      const digest = await sha256Hex(buf);
      if (digest !== uploadHash) {
        const parsed = readCsvBytes(buf);
        const auto = autoMapColumns(parsed.columns);
        setRawCsv(parsed);
        setRawName(file.name);
        setColumnMapping(auto);
        setUploadHash(digest);
        setPreparedJob(null);
        setSafetyConfirmed(false);
        resetReplay();
      }
    } catch (err) {
      setRawCsv(null);
      setPreparedJob(null);
      setCsvError(err instanceof Error ? err.message : String(err));
    }
  };

  const handlePrepareReplay = async () => {
    if (!rawCsv) return;
    setCsvError(null);
    setPrepareSuccess(null);
    setPreparing(true);
    try {
      const prepared = prepareJob(rawCsv, columnMapping, Number(fallbackInterval));
      const preloadResp = await fetch('/api/models/preload', { method: 'POST' });
      const preloadData = await preloadResp.json();
      if (!preloadResp.ok) {
        throw new Error(preloadData?.error || 'Could not load the nine trained XGBoost models.');
      }
      setPreparedJob(prepared);
      preparedJobRef.current = prepared;
      resetReplay();
      setPrepareSuccess(
        `CSV validated. Heater command is limited to 0–${HEATER_MAX_PWM_PCT.toFixed(0)}% PWM (about 0–${HEATER_MAX_SAFE_POWER_W.toFixed(2)} W estimated).`
      );
    } catch (err) {
      setPreparedJob(null);
      setCsvError(err instanceof Error ? err.message : String(err));
    } finally {
      setPreparing(false);
    }
  };

  const telem = linkSnap.telemetry;

  const canArm = Boolean(
    linkSnap.connected &&
      linkSnap.ready &&
      linkSnap.sequenceSynced &&
      telem &&
      telem.sensor_ok &&
      telem.pwm_init_ok === true &&
      !telem.requires_rearm &&
      telem.sensor_temp_c !== null &&
      telem.sensor_temp_c !== undefined &&
      Number(telem.sensor_temp_c) < RIG_SOFTWARE_CUTOFF_C &&
      safetyConfirmed &&
      preparedJob !== null &&
      running
  );

  const canClearFault = canClearRecoveredFault(telem, {
    linkConnected: linkSnap.connected,
    linkReady: linkSnap.ready,
    sequenceSynced: linkSnap.sequenceSynced,
    cutoffC: RIG_SOFTWARE_CUTOFF_C,
  });

  const disarmLabel = canClearFault
    ? 'Clear recovered fault / disarm'
    : 'Disarm outputs';
  const disarmEnabled = Boolean(
    linkSnap.connected &&
      linkSnap.ready &&
      linkSnap.sequenceSynced &&
      (deviceArmed || canClearFault)
  );

  const portOptions = useMemo(() => {
    if (ports.length > 0) return ports;
    return linkSnap.webSerialSupported
      ? ['Select USB / COM port…']
      : ['No COM port detected'];
  }, [ports, linkSnap.webSerialSupported]);

  const canClickConnect =
    ports.length > 0 || linkSnap.webSerialSupported;

  const supportedStages = useMemo(() => {
    if (!preparedJob) return [];
    return WINDOWS_S.filter((w) => w <= preparedJob.duration_s);
  }, [preparedJob]);

  const replayDone = preparedJob !== null && rowIndex >= preparedJob.rows.length;

  const latestPredictionsTail = useMemo(
    () => predictionHistory.slice(-25),
    [predictionHistory]
  );

  const renderHardwareStatus = () => {
    if (linkSnap.connected && linkSnap.ready && !linkSnap.sequenceSynced) {
      return (
        <div className="grid grid-cols-1 md:grid-cols-4 gap-3 items-center mt-3">
          <div>
            <span className="eco-status eco-status-off">● SYNCHRONIZING</span>
          </div>
          <div className="md:col-span-3 eco-footnote">
            Protocol v7 hello received; waiting for telemetry sequence synchronization. No actuator commands are sent yet.
          </div>
        </div>
      );
    }
    if (linkSnap.connected && linkSnap.ready && telem) {
      return (
        <div className="grid grid-cols-1 md:grid-cols-4 gap-3 items-center mt-3">
          <div>
            <span className="eco-status">● ESP32 ONLINE · TELEMETRY LIVE</span>
          </div>
          <div className="md:col-span-3 eco-footnote">
            Firmware protocol v7 · Port {linkSnap.port} · {BAUD_RATE.toLocaleString()} baud · Fresh sensor/PWM feedback received
          </div>
        </div>
      );
    }
    if (linkSnap.connected && linkSnap.ready) {
      return (
        <div className="grid grid-cols-1 md:grid-cols-4 gap-3 items-center mt-3">
          <div>
            <span className="eco-status eco-status-off">● CONNECTED · NO FRESH TELEMETRY</span>
          </div>
          <div className="md:col-span-3 eco-footnote">
            Protocol v7 handshake succeeded on {linkSnap.port}, but no current telemetry packet is available.
          </div>
        </div>
      );
    }
    if (linkSnap.connected) {
      return (
        <div className="grid grid-cols-1 md:grid-cols-4 gap-3 items-center mt-3">
          <div>
            <span className="eco-status eco-status-off">● WAITING</span>
          </div>
          <div className="md:col-span-3">
            {linkSnap.error ? (
              <div className="eco-alert eco-alert-warning">{linkSnap.error}</div>
            ) : (linkSnap.connectionAgeS ?? 0) > 10 ? (
              <div className="eco-alert eco-alert-warning">
                No protocol-v7 hello received after 10 seconds. Upload the v7 ESP32 sketch, confirm 115200 baud, and close Arduino Serial Monitor/Plotter or other COM-port apps.
              </div>
            ) : (
              <span className="eco-footnote">
                COM port opened; waiting for the ESP32 to reboot and send its protocol-v7 hello.
              </span>
            )}
          </div>
        </div>
      );
    }
    if (linkSnap.error) {
      return (
        <div className="grid grid-cols-1 md:grid-cols-4 gap-3 items-center mt-3">
          <div>
            <span className="eco-status eco-status-off">● ERROR</span>
          </div>
          <div className="md:col-span-3">
            <div className="eco-alert eco-alert-error">{linkSnap.error}</div>
          </div>
        </div>
      );
    }
    return (
      <div className="grid grid-cols-1 md:grid-cols-4 gap-3 items-center mt-3">
        <div>
          <span className="eco-status eco-status-off">● OFFLINE</span>
        </div>
        <div className="md:col-span-3 eco-footnote">
          Offline analysis is available. COM-port detection refreshes automatically. If no port appears, reconnect the USB cable; close Arduino Serial Monitor/Plotter and other serial apps.
        </div>
      </div>
    );
  };

  return (
    <div className="eco-page-container">
      {/* Header */}
      <div className="eco-hero">
        <div className="eco-hero-title">ECO-DC · GPU Thermal Control</div>
        <div className="eco-hero-sub">
          Upload NVIDIA telemetry → replay at 1 Hz → staged XGBoost model takeover with a 10-second refresh → control heater and ESP32 fan → monitor live feedback.
        </div>
      </div>

      {/* 01 · Hardware link */}
      <section className="eco-section-card">
        <div className="eco-step">01 · Hardware link</div>
        <h2 className="eco-section-title">ESP32 connection</h2>

        <div className="grid grid-cols-1 md:grid-cols-12 gap-3 items-end">
          <div className="md:col-span-6">
            <label
              htmlFor="esp32-port"
              className="block text-sm font-semibold text-[#334b5b] mb-1.5"
            >
              ESP32 USB / COM port
            </label>
            <select
              id="esp32-port"
              className="eco-select"
              value={selectedPort}
              onChange={(e) => setSelectedPort(e.target.value)}
            >
              {portOptions.map((opt) => (
                <option key={opt} value={opt}>
                  {opt}
                </option>
              ))}
            </select>
          </div>
          <div className="md:col-span-3">
            <button
              type="button"
              className="eco-btn eco-btn-primary w-full"
              disabled={!canClickConnect}
              onClick={() => void handleConnect()}
            >
              Connect
            </button>
          </div>
          <div className="md:col-span-3">
            <button
              type="button"
              className="eco-btn w-full"
              disabled={!linkSnap.connected}
              onClick={() => void handleDisconnect()}
            >
              Disconnect
            </button>
          </div>
        </div>

        {connectMessage && (
          <div className="eco-alert eco-alert-success mt-3">{connectMessage}</div>
        )}
        {connectError && (
          <div className="eco-alert eco-alert-error mt-3">{connectError}</div>
        )}

        {renderHardwareStatus()}

        {telem && (
          <div className="mt-4 space-y-3">
            <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
              <MetricCard
                label="ESP32 heatsink temperature"
                value={
                  telem.sensor_temp_c !== null && telem.sensor_temp_c !== undefined
                    ? `${Number(telem.sensor_temp_c).toFixed(1)} °C`
                    : '—'
                }
              />
              <MetricCard
                label="Fan PWM command · blue wire"
                value={
                  telem.fan_pwm_applied_pct !== null &&
                  telem.fan_pwm_applied_pct !== undefined
                    ? `${Number(telem.fan_pwm_applied_pct).toFixed(1)}%`
                    : '—'
                }
              />
              <MetricCard
                label="Heater PWM command · GPIO18"
                value={`${Number(telem.heater_pwm_applied_pct ?? 0).toFixed(1)}%`}
              />
              <MetricCard
                label="Fan tachometer"
                value={
                  telem.fan_rpm !== null && telem.fan_rpm !== undefined
                    ? `${Math.round(Number(telem.fan_rpm)).toLocaleString()} RPM`
                    : '—'
                }
              />
            </div>

            <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
              <MetricCard
                label="Cooling tier selected by ESP32"
                value={String(telem.tier ?? '—')}
              />
              <MetricCard
                label="DS18B20 sensor"
                value={
                  telem.sensor_degraded
                    ? 'RETRYING · HEATER OFF'
                    : telem.sensor_ok
                      ? 'OK'
                      : telem.safety_state === 'SENSOR_STARTUP'
                        ? 'STARTING'
                        : 'FAULT'
                }
              />
              <MetricCard
                label="Fan tachometer"
                value={
                  !telem.fan_demand_active
                    ? 'IDLE · NO PULSES EXPECTED'
                    : telem.fan_ok
                      ? 'OK'
                      : telem.safety_state === 'FAN_SPINUP'
                        ? 'STARTING'
                        : 'CHECKING / NO RPM'
                }
              />
              <MetricCard
                label="Hardware state"
                value={
                  telem.armed
                    ? 'ARMED'
                    : telem.requires_rearm
                      ? 'DISARMED · SAFETY LOCK'
                      : 'DISARMED'
                }
              />
            </div>

            {telem.pwm_init_ok === false && (
              <div className="eco-alert eco-alert-error">
                ESP32 PWM initialization failed. Fan output is released for full-speed fail-safe, heater remains OFF. Check the selected ESP32 board/core and LEDC setup.
              </div>
            )}
            {telem.sensor_degraded && (
              <div className="eco-alert eco-alert-warning">
                The DS18B20 returned a temporary invalid sample. Heater PWM is temporarily forced to 0% while the ESP32 retries; a persistent fault will trigger the independent software fail-safe.
              </div>
            )}

            <div className="eco-footnote">
              Last valid DS18B20 sample:{' '}
              {telem.sensor_sample_age_ms !== null &&
              telem.sensor_sample_age_ms !== undefined
                ? `${Math.trunc(Number(telem.sensor_sample_age_ms))} ms`
                : 'not available'}{' '}
              ago · PC/ESP32 command acknowledgement:{' '}
              {telem.serial_latency_ms !== null &&
              telem.serial_latency_ms !== undefined
                ? `${Number(telem.serial_latency_ms).toFixed(1)} ms`
                : 'awaiting acknowledgement'}
            </div>

            {(() => {
              const safetyState = String(telem.safety_state ?? 'UNKNOWN');
              const safetyReason = String(
                telem.reason ?? 'No firmware explanation received.'
              );
              if (
                telem.requires_rearm ||
                safetyState.endsWith('FAILSAFE') ||
                safetyState === 'RIG_OVER_TEMP_LOCKOUT'
              ) {
                return (
                  <div className="eco-alert eco-alert-error">
                    ESP32 safety state: {safetyState} — {safetyReason}
                  </div>
                );
              }
              if (
                [
                  'SENSOR_RETRY',
                  'FAN_SPINUP',
                  'SENSOR_STARTUP',
                  'WAITING_FOR_PREDICTION',
                ].includes(safetyState)
              ) {
                return (
                  <div className="eco-alert eco-alert-warning">
                    ESP32 status: {safetyState} — {safetyReason}
                  </div>
                );
              }
              return null;
            })()}

            <div className="eco-footnote">
              At boot, while disarmed, and before the first valid prediction, fan PWM is 0% (minimum/stop request) and heater PWM is 0%. A fault before any cooling tier starts keeps the fan idle because the heater has never been enabled; faults after thermal control starts request full fan. A prediction activates its cooling tier; heater PWM is held OFF until fresh fan tach pulses confirm rotation. Persistent sensor, fan, PWM or host communication faults request 100% fan and force the heater OFF. A missing/stale model prediction leaves the simulated heater OFF and fan idle until a fresh prediction arrives. Some 4-wire fans do not support a true zero-RPM stop, so confirm the physical fan response. The DS18B20 measures the prototype heatsink, not the NVIDIA GPU.
            </div>
          </div>
        )}

        {linkSnap.connected &&
          linkSnap.ready &&
          linkSnap.sequenceSynced &&
          telem === null && (
            <div className="eco-alert eco-alert-warning mt-3">
              Firmware handshake succeeded, but live sensor/PWM telemetry is missing or older than 5 seconds. Hardware arming remains disabled.
            </div>
          )}

        <div className="mt-4 pt-3 border-t border-[#e4ecf1]">
          <label className="flex items-start gap-2.5 text-sm font-medium text-[#334b5b] cursor-pointer">
            <input
              type="checkbox"
              className="mt-0.5 h-4 w-4 accent-[#087e70]"
              checked={safetyConfirmed}
              disabled={!(linkSnap.connected && linkSnap.ready)}
              onChange={(e) => setSafetyConfirmed(e.target.checked)}
            />
            <span>
              I have checked the fan pinout, MOSFET/transistor wiring, fuses, heater mounting, independent thermal cutoff and emergency power disconnect.
            </span>
          </label>

          <div className="grid grid-cols-1 md:grid-cols-12 gap-3 items-start mt-3">
            <div className="md:col-span-3">
              <button
                type="button"
                className="eco-btn eco-btn-primary w-full"
                disabled={!canArm}
                onClick={() => {
                  deviceArmedRef.current = true;
                  setDeviceArmed(true);
                }}
              >
                Arm hardware
              </button>
            </div>
            <div className="md:col-span-3">
              <button
                type="button"
                className="eco-btn w-full"
                disabled={!disarmEnabled}
                onClick={() => void disarmDevice()}
              >
                {disarmLabel}
              </button>
            </div>
            <div className="md:col-span-6 eco-footnote">
              Arm requires live DS18B20 readings, a safe temperature and a prepared replay. The fan remains at 0% until the first prediction; fresh tach pulses are required before heater PWM is enabled. Clear recovered fault / disarm is available when the DS18B20 is healthy, below the cutoff, and PWM initialized; it forces heater OFF and does not certify the fan. Fresh tach pulses are still mandatory after re-arming, before heater output. An overtemperature or PWM-init lockout requires inspection and an ESP32 restart or repair.
            </div>
          </div>
        </div>
      </section>

      {/* 02 · Workload input */}
      <section className="eco-section-card">
        <div className="eco-step">02 · Workload input</div>
        <h2 className="eco-section-title">Upload one GPU job CSV</h2>

        <div className="grid grid-cols-1 md:grid-cols-12 gap-4 items-start">
          <div className="md:col-span-8">
            <label className="block text-sm font-semibold text-[#334b5b] mb-1.5">
              NVIDIA-SMI / prepared GPU telemetry CSV
            </label>
            <label className="flex items-center justify-between gap-4 bg-white border border-dashed border-[#9eb2c0] rounded-[12px] px-4 py-3.5 cursor-pointer hover:border-[#087e70] transition-colors">
              <div className="flex items-center gap-3">
                <Upload className="w-5 h-5 text-[#30495a] shrink-0" />
                <div>
                  <div className="text-sm font-semibold text-[#30495a]">
                    {rawName ? rawName : 'Drag and drop or browse a CSV file'}
                  </div>
                  <div className="text-xs text-[#526575]">
                    CSV text is accepted even when named .csv.xls. A real Excel workbook is not accepted.
                  </div>
                </div>
              </div>
              <span className="eco-btn text-xs py-1.5 px-3 min-h-0 shrink-0">
                Browse files
              </span>
              <input
                type="file"
                accept=".csv,.xls,text/csv"
                className="hidden"
                onChange={(e) => {
                  const file = e.target.files?.[0] ?? null;
                  void handleFileUpload(file);
                }}
              />
            </label>
          </div>

          <div className="md:col-span-4">
            <label
              htmlFor="fallback-interval"
              className="block text-sm font-semibold text-[#334b5b] mb-1.5"
            >
              Fallback sample interval (s)
            </label>
            <input
              id="fallback-interval"
              type="number"
              className="eco-input"
              min={0.01}
              max={3600}
              step={0.1}
              value={fallbackInterval}
              onChange={(e) => setFallbackInterval(Number(e.target.value))}
            />
            <div className="eco-footnote mt-1">
              Used only when no usable time or runtime column is present.
            </div>
          </div>
        </div>

        {csvError && <div className="eco-alert eco-alert-error mt-3">{csvError}</div>}

        {rawCsv ? (
          <div className="mt-4 space-y-3">
            <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
              <MetricCard label="Uploaded file" value={rawName ?? 'CSV'} />
              <MetricCard
                label="Source records"
                value={rawCsv.rows.length.toLocaleString()}
              />
              <MetricCard
                label="Available columns"
                value={String(rawCsv.columns.length)}
              />
            </div>

            <div className="eco-expander">
              <button
                type="button"
                className="w-full flex items-center justify-between px-4 py-3 text-sm font-semibold text-[#172b3a] hover:bg-[#f7fafb]"
                onClick={() => setMappingExpanded((prev) => !prev)}
              >
                <span>Review the seven model input columns</span>
                {mappingExpanded ? (
                  <ChevronDown className="w-4 h-4 text-[#526575]" />
                ) : (
                  <ChevronRight className="w-4 h-4 text-[#526575]" />
                )}
              </button>
              {mappingExpanded && (
                <div className="px-4 pb-4 pt-1 border-t border-[#e7edf1]">
                  <p className="eco-footnote mb-3">
                    Check each selection. The seven features must refer to GPU telemetry, not CPU or system-RAM measurements.
                  </p>
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                    {FEATURES.map((feat) => (
                      <div key={feat.key}>
                        <label
                          htmlFor={`map-${feat.key}`}
                          className="block text-sm font-semibold text-[#334b5b] mb-1"
                        >
                          {feat.label} ({feat.unit})
                        </label>
                        <select
                          id={`map-${feat.key}`}
                          className="eco-select"
                          value={columnMapping[feat.key] ?? '— not mapped —'}
                          onChange={(e) => {
                            const val = e.target.value;
                            setColumnMapping((prev) => ({
                              ...prev,
                              [feat.key]: val === '— not mapped —' ? null : val,
                            }));
                          }}
                        >
                          <option value="— not mapped —">— not mapped —</option>
                          {rawCsv.columns.map((col) => (
                            <option key={col} value={col}>
                              {col}
                            </option>
                          ))}
                        </select>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>

            <button
              type="button"
              className="eco-btn eco-btn-primary w-full"
              disabled={preparing}
              onClick={() => void handlePrepareReplay()}
            >
              {preparing
                ? 'Checking telemetry, preparing one-second rows and loading all nine XGBoost models…'
                : 'Prepare one-second replay'}
            </button>

            {prepareSuccess && (
              <div className="eco-alert eco-alert-success">{prepareSuccess}</div>
            )}
          </div>
        ) : (
          <div className="eco-alert eco-alert-info mt-4">
            Choose a CSV file to begin. The software can prepare data and run predictions without an ESP32 connected.
          </div>
        )}
      </section>

      {/* 03 · Replay control */}
      {preparedJob ? (
        <section className="eco-section-card">
          <div className="eco-step">03 · Replay control</div>
          <h2 className="eco-section-title">One-second workload replay</h2>

          <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
            <MetricCard
              label="Replay rows"
              value={preparedJob.rows.length.toLocaleString()}
            />
            <MetricCard
              label="Duration"
              value={`${preparedJob.duration_s.toLocaleString()} s`}
            />
            <MetricCard
              label="GPU power range"
              value={`${preparedJob.power_min_w.toFixed(1)}–${preparedJob.power_max_w.toFixed(1)} W`}
            />
            <MetricCard
              label="Available model stages"
              value={`${supportedStages.length} / 9`}
            />
          </div>

          <div className="eco-footnote mt-2.5">
            Time source: {preparedJob.time_source} · Source median interval:{' '}
            {preparedJob.source_interval_s.toFixed(3)} s · Rows removed:{' '}
            {preparedJob.dropped_rows} · Empty seconds filled:{' '}
            {preparedJob.filled_seconds}.
          </div>

          {preparedJob.duration_s < WINDOWS_S[0] && (
            <div className="eco-alert eco-alert-warning mt-3">
              This job is shorter than 10 seconds. The first 10-second model stage cannot be reached.
            </div>
          )}
          {preparedJob.filled_seconds > 0 && (
            <div className="eco-alert eco-alert-info mt-3">
              Some missing one-second bins were interpolated from adjacent telemetry readings.
            </div>
          )}

          <div className="grid grid-cols-1 md:grid-cols-3 gap-3 mt-4">
            <button
              type="button"
              className="eco-btn eco-btn-primary w-full"
              disabled={running || replayDone}
              onClick={() => {
                runningRef.current = true;
                setRunning(true);
              }}
            >
              Start / resume
            </button>
            <button
              type="button"
              className="eco-btn w-full"
              disabled={!running}
              onClick={() => {
                runningRef.current = false;
                setRunning(false);
                void disarmDevice();
              }}
            >
              Pause
            </button>
            <button
              type="button"
              className="eco-btn w-full"
              onClick={resetReplay}
            >
              Reset replay
            </button>
          </div>

          <div className="eco-footnote mt-3">
            Heater power commands are sent every second and capped at{' '}
            {HEATER_MAX_PWM_PCT.toFixed(0)}% PWM (about{' '}
            {HEATER_MAX_SAFE_POWER_W.toFixed(2)} W estimated). Prediction uses exclusive staged model takeover: 10s runs at 10s and every 10s until 30s; then 30s takes over and 10s stops. At 60s, 60s takes over and 30s stops, continuing through 120/180/240/300/360/600s. Only the active model runs, using its own latest N one-second rows.
          </div>
        </section>
      ) : (
        <div className="eco-alert eco-alert-info mb-4">
          After preparing the CSV, the replay controls and data summary will appear here.
        </div>
      )}

      {/* 04 · Live results */}
      <section className="eco-section-card">
        <div className="eco-step">04 · Live results</div>
        <h2 className="eco-section-title">
          Current GPU temperature vs XGBoost prediction
        </h2>

        {latestRow ? (
          <div className="space-y-3">
            {(() => {
              const currentGpu = latestRow.current_gpu_temp_c;
              const prediction = latestRow.predicted_peak_gpu_c;
              const predictionWindow = latestRow.prediction_window_s;
              const predictionMode = latestRow.prediction_mode;
              const inputStart = latestRow.prediction_input_start_s;
              const inputEnd = latestRow.prediction_input_end_s;
              const delta =
                prediction !== null ? prediction - currentGpu : null;
              const noPredictionLabel =
                predictionMode === 'prediction_stale_failsafe'
                  ? 'No fresh prediction'
                  : 'Waiting for active model';
              const inputLabel =
                inputStart !== null &&
                inputEnd !== null &&
                predictionWindow !== null
                  ? `${inputStart}–${inputEnd} s (${predictionWindow} rows)`
                  : 'Waiting for first model window';

              const rawNext =
                (PREDICTION_INTERVAL_S -
                  (Math.trunc(latestRow.elapsed_s) % PREDICTION_INTERVAL_S)) %
                PREDICTION_INTERVAL_S;
              const nextUpdate = rawNext === 0 ? PREDICTION_INTERVAL_S : rawNext;

              const progress =
                preparedJob && preparedJob.rows.length > 0
                  ? Math.min(rowIndex, preparedJob.rows.length) /
                    preparedJob.rows.length
                  : 0;

              return (
                <>
                  <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
                    <MetricCard
                      label="Current GPU temperature · CSV"
                      value={`${currentGpu.toFixed(1)} °C`}
                    />
                    <MetricCard
                      label="Predicted GPU peak"
                      value={
                        prediction !== null
                          ? `${prediction.toFixed(1)} °C`
                          : noPredictionLabel
                      }
                    />
                    <MetricCard
                      label="Active XGBoost model"
                      value={
                        predictionWindow ? `${predictionWindow} s model` : 'Not ready'
                      }
                    />
                    <MetricCard
                      label="Predicted peak − current"
                      value={
                        delta !== null
                          ? `${delta >= 0 ? '+' : ''}${delta.toFixed(1)} °C`
                          : '—'
                      }
                    />
                  </div>

                  <div className="eco-footnote">
                    Latest prediction input: {inputLabel}. One model is active at a time; each model takes over at its own threshold, then refreshes every {PREDICTION_INTERVAL_S} seconds using its own latest window.
                  </div>

                  {predictionMode === 'exclusive_rolling_window' &&
                  prediction !== null &&
                  predictionWindow !== null ? (
                    (() => {
                      const age = latestRow.prediction_age_s ?? 0;
                      const nextStage = supportedStages.find(
                        (w) => w > Math.trunc(latestRow.elapsed_s)
                      );
                      const stageNote =
                        nextStage !== undefined
                          ? `The ${predictionWindow}s model is the only model running. The ${nextStage}s model will take over in ${nextStage - Math.trunc(latestRow.elapsed_s)} seconds.`
                          : `The ${predictionWindow}s model is the final and only active stage.`;
                      return (
                        <div className="eco-alert eco-alert-info">
                          Active model: {predictionWindow}s. Input rows: {inputLabel}. Last prediction update: {age} seconds ago. {stageNote}
                        </div>
                      );
                    })()
                  ) : predictionMode === 'prediction_stale_failsafe' ? (
                    <div className="eco-alert eco-alert-error">
                      The active model failed or its prediction became stale. No older, shorter-window prediction is reused; no fresh prediction is sent to the ESP32.
                    </div>
                  ) : (
                    (() => {
                      const nextWindow = supportedStages.find(
                        (w) => w > Math.trunc(latestRow.elapsed_s)
                      );
                      const nextTrigger = nextWindow ?? WINDOWS_S[0];
                      return (
                        <div className="eco-alert eco-alert-warning">
                          Collecting telemetry until the next model threshold at {nextTrigger} seconds. The ESP32 remains in its no-prediction safe state.
                        </div>
                      );
                    })()
                  )}

                  <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
                    <MetricCard
                      label="Replay time"
                      value={`${latestRow.elapsed_s.toFixed(0)} s`}
                    />
                    <MetricCard
                      label="GPU power from CSV"
                      value={`${latestRow.gpu_power_w.toFixed(2)} W`}
                    />
                    <MetricCard
                      label="Next active-model update"
                      value={
                        preparedJob && !running && replayDone
                          ? 'Complete'
                          : `${nextUpdate} s`
                      }
                    />
                    <MetricCard
                      label="Heater PWM sent to ESP32"
                      value={`${latestRow.heater_pwm_sent_pct.toFixed(1)}%`}
                    />
                  </div>

                  {preparedJob && (
                    <div>
                      <div className="w-full h-2.5 bg-[#e2eaef] rounded-full overflow-hidden">
                        <div
                          className="h-full bg-[#087e70] transition-all duration-200"
                          style={{ width: `${(progress * 100).toFixed(1)}%` }}
                        />
                      </div>
                      <div className="eco-footnote mt-1.5">
                        Replay progress: {(progress * 100).toFixed(1)}% ·{' '}
                        {Math.min(rowIndex, preparedJob.rows.length).toLocaleString()} /{' '}
                        {preparedJob.rows.length.toLocaleString()} one-second records
                      </div>
                    </div>
                  )}

                  {replayHistory.length > 0 && (
                    <GpuComparisonChart history={replayHistory} />
                  )}
                </>
              );
            })()}
          </div>
        ) : (
          <div className="eco-alert eco-alert-info">
            Ready. Prepare and start a CSV replay to see current GPU temperature, model prediction and heater command.
          </div>
        )}

        {/* Live values reported by the ESP32 */}
        <div className="mt-6">
          <h3 className="text-[1.08rem] font-bold text-[#172b3a] mb-3">
            Live values reported by the ESP32
          </h3>

          {telem ? (
            <div className="space-y-3">
              <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
                <MetricCard
                  label="Physical heatsink · DS18B20"
                  value={
                    telem.sensor_temp_c !== null && telem.sensor_temp_c !== undefined
                      ? `${Number(telem.sensor_temp_c).toFixed(2)} °C`
                      : 'Sensor error'
                  }
                />
                <MetricCard
                  label="Predicted peak received by ESP32"
                  value={
                    telem.predicted_peak_gpu_c !== null &&
                    telem.predicted_peak_gpu_c !== undefined
                      ? `${Number(telem.predicted_peak_gpu_c).toFixed(1)} °C`
                      : 'Waiting for model'
                  }
                />
                <MetricCard
                  label="Heater PWM command · GPIO18"
                  value={`${Number(telem.heater_pwm_applied_pct ?? 0).toFixed(1)}%`}
                />
                <MetricCard
                  label="Fan PWM command · blue wire"
                  value={
                    telem.fan_pwm_applied_pct !== null &&
                    telem.fan_pwm_applied_pct !== undefined
                      ? `${Number(telem.fan_pwm_applied_pct).toFixed(1)}%`
                      : '—'
                  }
                />
              </div>

              <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
                <MetricCard
                  label="Fan speed · tachometer"
                  value={
                    telem.fan_rpm !== null && telem.fan_rpm !== undefined
                      ? `${Math.round(Number(telem.fan_rpm)).toLocaleString()} RPM`
                      : 'Waiting for RPM'
                  }
                />
                <MetricCard
                  label="ESP32-selected cooling tier"
                  value={String(telem.tier ?? '—')}
                />
                <MetricCard
                  label="Heater power · estimated"
                  value={`${Number(telem.heater_power_est_w ?? 0).toFixed(2)} W`}
                />
                <MetricCard
                  label="Hardware safety state"
                  value={String(telem.safety_state ?? '—')}
                />
              </div>

              {telem.last_command_error && (
                <div className="eco-alert eco-alert-warning">
                  ESP32 command status: {telem.last_command_error}
                </div>
              )}
              {telem.requires_rearm && (
                <div className="eco-alert eco-alert-error">
                  ESP32 safety lock is active. Outputs remain OFF until the fault is cleared and hardware is manually re-armed.
                </div>
              )}

              {lastCommandSeq !== null && linkSnap.lastAckSeqSeen >= lastCommandSeq ? (
                <div className="eco-alert eco-alert-success">
                  ESP32 communication confirmed: command #{lastCommandSeq} acknowledged. Telemetry received over USB serial.
                </div>
              ) : latestRow?.command_sent ? (
                <div className="eco-alert eco-alert-info">
                  Latest command #{lastCommandSeq} sent; waiting for its ESP32 acknowledgement. The board reports telemetry independently every 100 ms.
                </div>
              ) : (
                <div className="eco-footnote">
                  ESP32 telemetry link is active. Command acknowledgement appears after the PC sends a replay command.
                </div>
              )}

              <div className="eco-footnote">
                ESP32 decision: {telem.reason ?? '—'}
              </div>

              <div className="eco-expander">
                <button
                  type="button"
                  className="w-full flex items-center justify-between px-4 py-3 text-sm font-semibold text-[#172b3a] hover:bg-[#f7fafb]"
                  onClick={() => setPacketExpanded((prev) => !prev)}
                >
                  <span>Full ESP32 telemetry packet</span>
                  {packetExpanded ? (
                    <ChevronDown className="w-4 h-4 text-[#526575]" />
                  ) : (
                    <ChevronRight className="w-4 h-4 text-[#526575]" />
                  )}
                </button>
                {packetExpanded && (
                  <div className="overflow-x-auto border-t border-[#e7edf1]">
                    <table className="w-full text-sm text-left">
                      <thead className="bg-[#f5f8fa] text-[#526575] text-xs uppercase">
                        <tr>
                          <th className="px-4 py-2.5">Value</th>
                          <th className="px-4 py-2.5">Reading</th>
                          <th className="px-4 py-2.5">Unit</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#ebf0f4]">
                        {[
                          ['Acknowledged command sequence', telem.ack_seq, 'sequence'],
                          ['GPU power received from PC', telem.gpu_power_w, 'W'],
                          ['Predicted GPU peak received from PC', telem.predicted_peak_gpu_c, '°C'],
                          ['Prediction model window received', telem.prediction_window_s, 's'],
                          ['Prediction mode received', telem.prediction_mode ?? 'not reported by older firmware', ''],
                          ['Current physical temperature from DS18B20', telem.sensor_temp_c, '°C'],
                          ['DS18B20 retry/degraded state', telem.sensor_degraded, ''],
                          ['Consecutive invalid DS18B20 readings', telem.sensor_invalid_streak, 'samples'],
                          ['Age of last valid temperature sample', telem.sensor_sample_age_ms, 'ms'],
                          ['Age of last accepted PC command', telem.host_command_age_ms, 'ms'],
                          ['ESP32-selected cooling tier', telem.tier, ''],
                          ['Heater PWM requested by PC', telem.heater_pwm_requested_pct, '%'],
                          ['Heater PWM output set by ESP32', telem.heater_pwm_applied_pct, '%'],
                          ['Heater power', telem.heater_power_est_w, 'W (estimated)'],
                          ['Fan PWM output setting at fan control line', telem.fan_pwm_applied_pct, '%'],
                          ['ESP32 GPIO19 HIGH duty before transistor inversion', telem.fan_gpio_high_pct, '%'],
                          ['Fan tachometer speed', telem.fan_rpm, 'RPM'],
                          ['Fan demand active', telem.fan_demand_active, ''],
                          ['Fan tachometer healthy', telem.fan_ok, ''],
                          ['Re-arm required', telem.requires_rearm, ''],
                          ['Hardware armed', telem.armed, ''],
                          ['Safety state', telem.safety_state, ''],
                          ['Safety explanation', telem.reason, ''],
                        ].map(([label, reading, unit]) => (
                          <tr key={String(label)}>
                            <td className="px-4 py-2 text-[#172b3a] font-medium">
                              {String(label)}
                            </td>
                            <td className="px-4 py-2 text-[#172b3a] font-mono text-xs">
                              {reading === null || reading === undefined ? '—' : String(reading)}
                            </td>
                            <td className="px-4 py-2 text-[#526575]">{String(unit)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>

              <div className="eco-footnote">
                The ESP32 emits telemetry every 100 ms; the DS18B20 hardware panel refreshes every 250 ms and the replay panel approximately once per second. PWM values are the duty-cycle settings reported by firmware, not oscilloscope measurements. Heater watts are estimated from PWM, nominal 12 V and 15 Ω; they are not directly measured because no power meter is installed.
              </div>

              <Esp32TelemetryCharts history={telemetryHistory} />
            </div>
          ) : linkSnap.connected && linkSnap.ready ? (
            <div className="eco-alert eco-alert-warning">
              Serial connection is open, but no fresh ESP32 telemetry has arrived in the last five seconds. The ESP32 command watchdog protects the heater and will request full fan speed if PC commands stop.
            </div>
          ) : (
            <div className="eco-alert eco-alert-info">
              No ESP32 connected. CSV current-GPU-temperature and XGBoost prediction monitoring still work offline. Physical heatsink temperature, applied PWM and RPM appear here only after an ESP32 running protocol-v7 firmware is connected.
            </div>
          )}
        </div>

        {lastError && (
          <div className="eco-alert eco-alert-error mt-4">{lastError}</div>
        )}

        {latestPredictionsTail.length > 0 && (
          <div className="mt-6">
            <h3 className="text-[1.08rem] font-bold text-[#172b3a] mb-2.5">
              Active-model prediction history
            </h3>
            <div className="eco-table-wrap">
              <table className="w-full text-sm text-left">
                <thead className="bg-[#f5f8fa] text-[#526575] text-xs uppercase">
                  <tr>
                    <th className="px-4 py-2.5">Model</th>
                    <th className="px-4 py-2.5">Prediction at</th>
                    <th className="px-4 py-2.5">Input data</th>
                    <th className="px-4 py-2.5">Predicted GPU peak</th>
                    <th className="px-4 py-2.5">Inference time (ms)</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#ebf0f4]">
                  {latestPredictionsTail.map((rec) => (
                    <tr key={`${rec.elapsed_s}-${rec.model_window_s}`}>
                      <td className="px-4 py-2 font-medium text-[#172b3a]">
                        {rec.model}
                      </td>
                      <td className="px-4 py-2 text-[#172b3a]">{rec.prediction_at}</td>
                      <td className="px-4 py-2 text-[#172b3a]">{rec.input_data}</td>
                      <td className="px-4 py-2 font-semibold text-[#087e70]">
                        {rec.predicted_gpu_peak}
                      </td>
                      <td className="px-4 py-2 text-[#526575] font-mono text-xs">
                        {rec.inference_ms.toFixed(3)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="eco-footnote mt-2">
              Only the current stage model appears in each row. When a longer-window threshold is reached, the previous shorter model stops and the longer model takes over.
            </div>
          </div>
        )}

        {preparedJob !== null && replayDone && (
          <div className="eco-alert eco-alert-success mt-4">
            CSV replay complete. Model results are retained and physical outputs have been disarmed.
          </div>
        )}
      </section>

      <footer className="eco-footnote mt-2">
        ECO-DC prototype · CSV telemetry → one-second aggregation → XGBoost prediction + scaled heater command → ESP32 cooling tier/fan control → ESP32 sensor, PWM, RPM and safety feedback. The DS18B20 measures the separate physical test rig, not the NVIDIA GPU.
      </footer>
    </div>
  );
}
