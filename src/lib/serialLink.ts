import {
  BAUD_RATE,
  FIRMWARE_PROTOCOL,
  HEATER_MAX_PWM_PCT,
  SERIAL_STALE_S,
  WINDOWS_S,
} from './settings.ts';
import type { TelemetryPacket } from './safetyPolicy.ts';

interface WebSerialPort {
  open(options: { baudRate: number }): Promise<void>;
  close(): Promise<void>;
  readable: ReadableStream<Uint8Array> | null;
  writable: WritableStream<Uint8Array> | null;
  getInfo?: () => { usbVendorId?: number; usbProductId?: number };
}

interface WebSerialNavigator {
  serial?: {
    getPorts(): Promise<WebSerialPort[]>;
    requestPort(): Promise<WebSerialPort>;
  };
}

export interface SerialCommandPayload {
  type: 'command';
  seq: number;
  elapsed_s: number;
  gpu_power_w: number;
  heater_pwm_pct: number;
  predicted_peak_gpu_c: number | null;
  prediction_window_s: number;
  prediction_mode: string;
  arm: boolean;
}

export interface SerialLinkSnapshot {
  connected: boolean;
  ready: boolean;
  sequenceSynced: boolean;
  port: string | null;
  error: string | null;
  connectionAgeS: number | null;
  lastAckSeqSeen: number;
  telemetry: TelemetryPacket | null;
  webSerialSupported: boolean;
}

export class SerialDeviceLink {
  static readonly HEARTBEAT_INTERVAL_MS = 750;
  static readonly COMMAND_LEASE_MS = 10_000;
  static readonly HEATER_COMMAND_LEASE_MS = 2_500;

  private portObj: WebSerialPort | null = null;
  private reader: ReadableStreamDefaultReader<Uint8Array> | null = null;
  private writer: WritableStreamDefaultWriter<Uint8Array> | null = null;
  private heartbeatTimer: ReturnType<typeof setInterval> | null = null;
  private stopRequested = false;

  public port: string | null = null;
  public connected = false;
  public ready = false;
  public sequenceSynced = false;
  public error: string | null = null;
  public connectedAtMs: number | null = null;
  public lastRxMs: number | null = null;
  public latestTelemetry: TelemetryPacket | null = null;
  public latestHello: Record<string, unknown> | null = null;
  public lastCommand: SerialCommandPayload | null = null;
  public lastAckSeqSeen = -1;

  private heartbeatEnabled = false;
  private lastAppCommandMs: number | null = null;
  private seq = 0;
  private sentAt = new Map<number, number>();
  private portRegistry = new Map<string, WebSerialPort>();
  private encoder = new TextEncoder();

  public static isWebSerialSupported(): boolean {
    if (typeof navigator === 'undefined') return false;
    const nav = navigator as unknown as WebSerialNavigator;
    return Boolean(nav.serial && typeof nav.serial.getPorts === 'function');
  }

  public async listPorts(): Promise<string[]> {
    if (!SerialDeviceLink.isWebSerialSupported()) {
      return [];
    }
    try {
      const nav = navigator as unknown as WebSerialNavigator;
      const ports = await nav.serial!.getPorts();
      this.portRegistry.clear();
      const labels: string[] = [];
      ports.forEach((p, idx) => {
        const info = p.getInfo?.();
        const vid = info?.usbVendorId
          ? `0x${info.usbVendorId.toString(16).padStart(4, '0')}`
          : null;
        const pid = info?.usbProductId
          ? `0x${info.usbProductId.toString(16).padStart(4, '0')}`
          : null;
        const label =
          vid && pid ? `USB Serial ${idx + 1} (${vid}:${pid})` : `USB Serial ${idx + 1}`;
        this.portRegistry.set(label, p);
        labels.push(label);
      });
      return labels;
    } catch {
      return [];
    }
  }

  public async connect(portLabel: string, baud: number = BAUD_RATE): Promise<void> {
    if (!SerialDeviceLink.isWebSerialSupported()) {
      throw new Error('Select a detected ESP32 COM port first.');
    }
    await this.close();
    const nav = navigator as unknown as WebSerialNavigator;
    let selectedPort = this.portRegistry.get(portLabel) ?? null;
    if (!selectedPort) {
      try {
        selectedPort = await nav.serial!.requestPort();
      } catch (err) {
        const msg = err instanceof Error ? err.message : String(err);
        throw new Error(`Could not open serial port: ${msg}`);
      }
    }

    try {
      await selectedPort.open({ baudRate: baud });
      this.portObj = selectedPort;
      this.port = portLabel.startsWith('No COM') ? 'USB Serial' : portLabel;
      this.connected = true;
      this.connectedAtMs = performance.now();
      this.lastRxMs = null;
      this.ready = false;
      this.sequenceSynced = false;
      this.error = null;
      this.latestTelemetry = null;
      this.latestHello = null;
      this.lastCommand = null;
      this.lastAckSeqSeen = -1;
      this.sentAt.clear();
      this.lastAppCommandMs = null;
      this.heartbeatEnabled = false;
      this.stopRequested = false;

      if (selectedPort.writable) {
        this.writer = selectedPort.writable.getWriter();
      }
      void this.readLoop(selectedPort);
      this.heartbeatTimer = setInterval(() => {
        void this.sendHeartbeatOnce();
      }, SerialDeviceLink.HEARTBEAT_INTERVAL_MS);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      this.connected = false;
      this.ready = false;
      this.sequenceSynced = false;
      this.connectedAtMs = null;
      this.error = msg;
      throw new Error(`Could not open ${portLabel}: ${msg}`);
    }
  }

  private async readLoop(serialPort: WebSerialPort): Promise<void> {
    if (!serialPort.readable) return;
    const decoder = new TextDecoder('utf-8', { fatal: false });
    let buffer = '';
    try {
      this.reader = serialPort.readable.getReader();
      while (!this.stopRequested) {
        const { value, done } = await this.reader.read();
        if (done) break;
        if (!value) continue;
        buffer += decoder.decode(value, { stream: true });
        let newlineIdx = buffer.indexOf('\n');
        while (newlineIdx !== -1) {
          const line = buffer.slice(0, newlineIdx).trim();
          buffer = buffer.slice(newlineIdx + 1);
          if (line) {
            this.handleLine(line);
          }
          newlineIdx = buffer.indexOf('\n');
        }
      }
    } catch (err) {
      if (!this.stopRequested) {
        const msg = err instanceof Error ? err.message : String(err);
        this.error = `Serial reader stopped: ${msg}`;
        this.connected = false;
        this.ready = false;
        this.sequenceSynced = false;
      }
    }
  }

  private handleLine(line: string): void {
    let msg: Record<string, unknown>;
    try {
      const parsed = JSON.parse(line);
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return;
      msg = parsed as Record<string, unknown>;
    } catch {
      return;
    }

    const nowSec = performance.now() / 1000;
    msg._received_monotonic = nowSec;
    this.lastRxMs = performance.now();
    const kind = msg.type;

    if (kind === 'hello') {
      const proto = Number(msg.protocol ?? 0);
      const validHello =
        msg.device === 'ECO-DC-ESP32' && proto === FIRMWARE_PROTOCOL;
      if (validHello) {
        this.latestHello = msg;
        this.ready = true;
        this.error = null;
      } else {
        this.ready = false;
        this.sequenceSynced = false;
        this.error = `The connected board is not running the matching ECO-DC protocol v${FIRMWARE_PROTOCOL} firmware. Upload the matching firmware sketch.`;
      }
    } else if (kind === 'telemetry' && this.ready) {
      if (!this.syncSequenceFromTelemetry(msg)) {
        this.ready = false;
        this.sequenceSynced = false;
        this.error = `Protocol v${FIRMWARE_PROTOCOL} telemetry is missing a valid last_seq field; no commands will be sent.`;
        return;
      }
      const ack = msg.ack_seq;
      if (ack !== null && ack !== undefined) {
        const ackVal = Number(ack);
        if (Number.isInteger(ackVal)) {
          if (ackVal >= 0) {
            this.lastAckSeqSeen = Math.max(this.lastAckSeqSeen, ackVal);
          }
          const sentAt = this.sentAt.get(ackVal);
          if (sentAt !== undefined) {
            this.sentAt.delete(ackVal);
            msg.serial_latency_ms = Math.round((performance.now() - sentAt) * 100) / 100;
          }
        }
      }
      this.latestTelemetry = msg as TelemetryPacket;
    }

    if (this.sentAt.size > 128) {
      const keys = Array.from(this.sentAt.keys()).sort((a, b) => a - b);
      for (const k of keys.slice(0, keys.length - 64)) {
        this.sentAt.delete(k);
      }
    }
  }

  private syncSequenceFromTelemetry(msg: Record<string, unknown>): boolean {
    if (!('last_seq' in msg)) return false;
    const firmwareSeq = Number(msg.last_seq);
    if (!Number.isInteger(firmwareSeq) || firmwareSeq < -1) return false;
    this.seq = Math.max(this.seq, firmwareSeq);
    this.sequenceSynced = true;
    return true;
  }

  public suspendHeartbeat(): void {
    this.heartbeatEnabled = false;
  }

  private async sendHeartbeatOnce(): Promise<boolean> {
    const now = performance.now();
    if (
      !this.connected ||
      !this.ready ||
      !this.sequenceSynced ||
      !this.writer ||
      !this.heartbeatEnabled ||
      !this.lastCommand ||
      !this.lastCommand.arm
    ) {
      return false;
    }
    if (
      this.lastAppCommandMs === null ||
      now - this.lastAppCommandMs > SerialDeviceLink.COMMAND_LEASE_MS
    ) {
      this.heartbeatEnabled = false;
      return false;
    }

    this.seq += 1;
    const command: SerialCommandPayload = {
      ...this.lastCommand,
      seq: this.seq,
    };
    if (now - this.lastAppCommandMs > SerialDeviceLink.HEATER_COMMAND_LEASE_MS) {
      command.heater_pwm_pct = 0.0;
    }
    try {
      await this.writer.write(this.encoder.encode(JSON.stringify(command) + '\n'));
      this.sentAt.set(command.seq, now);
      this.lastCommand = command;
      return true;
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      this.error = `Serial heartbeat failed: ${msg}`;
      this.connected = false;
      this.ready = false;
      this.sequenceSynced = false;
      this.heartbeatEnabled = false;
      return false;
    }
  }

  public async sendCommand(params: {
    elapsedS: number;
    gpuPowerW: number;
    heaterPwmPct: number;
    predictedPeakGpuC: number | null;
    predictionWindowS: number | null;
    armed: boolean;
    predictionMode?: string;
  }): Promise<SerialCommandPayload | null> {
    if (!this.connected || !this.ready || !this.sequenceSynced || !this.writer) {
      return null;
    }
    const {
      elapsedS,
      gpuPowerW,
      heaterPwmPct,
      predictedPeakGpuC,
      predictionWindowS,
      armed,
      predictionMode = 'early_window',
    } = params;

    if (
      !Number.isFinite(elapsedS) ||
      !Number.isFinite(gpuPowerW) ||
      !Number.isFinite(heaterPwmPct)
    ) {
      throw new Error('Serial command contains a non-finite numeric value.');
    }
    if (elapsedS < 0) throw new Error('Elapsed replay time cannot be negative.');
    if (gpuPowerW < 0) throw new Error('GPU power cannot be negative.');
    if (heaterPwmPct < 0 || heaterPwmPct > HEATER_MAX_PWM_PCT) {
      throw new Error(`Heater PWM must be between 0 and ${HEATER_MAX_PWM_PCT.toFixed(0)}%.`);
    }
    let prediction: number | null = null;
    if (predictedPeakGpuC !== null) {
      if (
        !Number.isFinite(predictedPeakGpuC) ||
        predictedPeakGpuC <= -20 ||
        predictedPeakGpuC >= 150
      ) {
        throw new Error('Predicted GPU temperature must be between -20 and 150 °C.');
      }
      prediction = Math.round(predictedPeakGpuC * 100) / 100;
    }
    const windowVal = Math.trunc(predictionWindowS ?? 0);
    if (windowVal !== 0 && !(WINDOWS_S as readonly number[]).includes(windowVal)) {
      throw new Error('Prediction window is not one of the installed model stages.');
    }

    const blockedModes = new Set([
      'waiting_for_first_model',
      'prediction_stale_failsafe',
      'disarmed',
      'waiting',
    ]);
    const predictionReady = prediction !== null && !blockedModes.has(predictionMode);
    const heaterCommand = armed && predictionReady ? heaterPwmPct : 0.0;

    try {
      this.seq += 1;
      const command: SerialCommandPayload = {
        type: 'command',
        seq: this.seq,
        elapsed_s: Math.round(elapsedS * 100) / 100,
        gpu_power_w: Math.round(gpuPowerW * 1000) / 1000,
        heater_pwm_pct: Math.round(heaterCommand * 100) / 100,
        predicted_peak_gpu_c: prediction,
        prediction_window_s: windowVal,
        prediction_mode: predictionMode,
        arm: Boolean(armed),
      };
      await this.writer.write(this.encoder.encode(JSON.stringify(command) + '\n'));
      const now = performance.now();
      this.sentAt.set(command.seq, now);
      this.lastCommand = command;
      this.lastAppCommandMs = now;
      this.heartbeatEnabled = Boolean(armed);
      return command;
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      this.error = `Could not send command: ${msg}`;
      this.connected = false;
      this.ready = false;
      this.sequenceSynced = false;
      return null;
    }
  }

  public async sendDisarm(): Promise<SerialCommandPayload | null> {
    if (!this.connected || !this.ready) return null;
    return this.sendCommand({
      elapsedS: 0,
      gpuPowerW: 0,
      heaterPwmPct: 0,
      predictedPeakGpuC: null,
      predictionWindowS: null,
      armed: false,
      predictionMode: 'disarmed',
    });
  }

  public getTelemetry(maxAgeS: number = SERIAL_STALE_S): TelemetryPacket | null {
    const msg = this.latestTelemetry;
    if (!msg || typeof msg._received_monotonic !== 'number') return null;
    const age = performance.now() / 1000 - msg._received_monotonic;
    if (age < 0 || age > maxAgeS) return null;
    return { ...msg };
  }

  public getConnectionAgeS(): number | null {
    if (!this.connected || this.connectedAtMs === null) return null;
    return Math.max(0, (performance.now() - this.connectedAtMs) / 1000);
  }

  public snapshot(): SerialLinkSnapshot {
    return {
      connected: this.connected,
      ready: this.ready,
      sequenceSynced: this.sequenceSynced,
      port: this.port,
      error: this.error,
      connectionAgeS: this.getConnectionAgeS(),
      lastAckSeqSeen: this.lastAckSeqSeen,
      telemetry: this.connected && this.ready ? this.getTelemetry() : null,
      webSerialSupported: SerialDeviceLink.isWebSerialSupported(),
    };
  }

  public async close(): Promise<void> {
    try {
      if (this.connected && this.ready) {
        await this.sendDisarm();
      }
    } catch {
      // ignore during teardown
    }
    this.stopRequested = true;
    this.suspendHeartbeat();
    if (this.heartbeatTimer !== null) {
      clearInterval(this.heartbeatTimer);
      this.heartbeatTimer = null;
    }
    this.connected = false;
    this.ready = false;
    this.sequenceSynced = false;
    this.connectedAtMs = null;
    this.lastRxMs = null;
    this.port = null;

    try {
      if (this.reader) {
        await this.reader.cancel();
        this.reader.releaseLock();
      }
    } catch {
      // ignore
    }
    this.reader = null;

    try {
      if (this.writer) {
        this.writer.releaseLock();
      }
    } catch {
      // ignore
    }
    this.writer = null;

    try {
      if (this.portObj) {
        await this.portObj.close();
      }
    } catch {
      // ignore
    }
    this.portObj = null;
    this.latestTelemetry = null;
    this.latestHello = null;
    this.lastCommand = null;
    this.sentAt.clear();
    this.lastAppCommandMs = null;
  }
}
