"""USB serial JSON-lines link for ECO-DC protocol version 7."""
from __future__ import annotations

import json
import math
import threading
import time
from collections import deque
from typing import Any

from config import settings as S


class SerialDeviceLink:
    """Threaded USB link; the ESP32 remains the final safety authority.

    A short-lived command keepalive protects the ESP32 watchdog from Streamlit
    rerun/inference jitter. It only repeats the last command while the app has
    refreshed its control lease recently; app exit or a stalled UI expires it.
    """

    HEARTBEAT_INTERVAL_S = 0.75
    COMMAND_LEASE_S = 10.0
    HEATER_COMMAND_LEASE_S = 2.5

    def __init__(self):
        self.ser = None
        self.port: str | None = None
        self.connected_at: float | None = None
        self.last_rx_monotonic: float | None = None
        self.connected = False
        self.ready = False
        self.sequence_synced = False
        self.error: str | None = None
        self.latest_telemetry: dict[str, Any] | None = None
        self.latest_hello: dict[str, Any] | None = None
        self.last_command: dict[str, Any] | None = None
        self.last_ack_seq_seen = -1
        self.log = deque(maxlen=100)
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._heartbeat_stop = threading.Event()
        self._heartbeat_thread: threading.Thread | None = None
        self._heartbeat_enabled = False
        self._last_app_command_monotonic: float | None = None
        self._write_lock = threading.Lock()
        self._seq = 0
        self._sent_at: dict[int, float] = {}

    def _sync_sequence_from_telemetry(self, msg: dict[str, Any]) -> bool:
        """Synchronize with the ESP32 before allowing any command to be sent."""
        if "last_seq" not in msg:
            return False
        try:
            firmware_seq = int(msg["last_seq"])
        except (TypeError, ValueError):
            return False
        if firmware_seq < -1:
            return False
        with self._write_lock:
            self._seq = max(self._seq, firmware_seq)
            self.sequence_synced = True
        return True

    @staticmethod
    def list_ports() -> list[str]:
        try:
            from serial.tools import list_ports
            return sorted({port.device for port in list_ports.comports()}, key=lambda p: (p.upper().startswith("COM"), p.upper()))
        except Exception:
            return []

    def connect(self, port: str, baud: int = S.BAUD_RATE) -> None:
        """Open one COM port and wait asynchronously for protocol-v7 hello + telemetry."""
        if not port or port.startswith("No COM"):
            raise RuntimeError("Select a detected ESP32 COM port first.")
        self.close()
        try:
            import serial
        except ImportError as exc:
            raise RuntimeError("pyserial is missing. Run setup_windows.bat first.") from exc

        try:
            # Configure the port before opening it. On Windows, opening a
            # pyserial port with default DTR/RTS levels can pulse the ESP32
            # auto-reset circuit and make the first handshake packet disappear.
            # The firmware repeats its hello, so we keep both modem lines low
            # and wait for the next hello instead of forcing a reset.
            serial_port = serial.Serial(
                port=None,
                baudrate=baud,
                timeout=0.15,
                write_timeout=1.0,
                xonxoff=False,
                rtscts=False,
                dsrdtr=False,
            )
            serial_port.port = port
            serial_port.dtr = False
            serial_port.rts = False
            serial_port.open()
            self.ser = serial_port
            self.port = port
            self.connected = True
            self.connected_at = time.monotonic()
            self.last_rx_monotonic = None
            self.ready = False
            self.sequence_synced = False
            self.error = None
            self.latest_telemetry = None
            self.latest_hello = None
            self.last_command = None
            self.last_ack_seq_seen = -1
            self._sent_at.clear()
            self._last_app_command_monotonic = None
            self._heartbeat_enabled = False
            self.log.clear()
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._reader,
                name="eco-dc-serial-reader",
                daemon=True,
            )
            self._thread.start()
            self._heartbeat_stop.clear()
            self._heartbeat_thread = threading.Thread(
                target=self._heartbeat_worker,
                name="eco-dc-command-heartbeat",
                daemon=True,
            )
            self._heartbeat_thread.start()
        except Exception as exc:
            self.connected = False
            self.ready = False
            self.sequence_synced = False
            self.connected_at = None
            self.error = str(exc)
            try:
                if self.ser is not None:
                    self.ser.close()
            except Exception:
                pass
            self.ser = None
            message = str(exc)
            low = message.lower()
            if "access is denied" in low or "permission" in low or "busy" in low:
                message = (
                    f"{port} is busy or access is denied. Close Arduino Serial Monitor/Plotter "
                    "and any other app using this port, then reconnect."
                )
            elif "could not open port" in low or "file not found" in low:
                message = f"Could not find {port}. Unplug/reconnect the ESP32 and refresh the COM-port list."
            self.error = message
            raise RuntimeError(f"Could not open {port}: {message}") from exc

    @property
    def connection_age_s(self) -> float | None:
        if not self.connected or self.connected_at is None:
            return None
        return max(0.0, time.monotonic() - self.connected_at)

    def _reader(self) -> None:
        serial_port = self.ser
        while not self._stop.is_set() and serial_port is not None:
            try:
                raw = serial_port.readline()
                if not raw:
                    continue
                try:
                    msg = json.loads(raw.decode("utf-8", errors="strict").strip())
                except (UnicodeDecodeError, json.JSONDecodeError):
                    # Ignore boot chatter or incomplete lines; the device sends
                    # a fresh protocol hello and telemetry periodically.
                    continue
                if not isinstance(msg, dict):
                    continue

                msg["_received_monotonic"] = time.monotonic()
                self.last_rx_monotonic = msg["_received_monotonic"]
                kind = msg.get("type")

                if kind == "hello":
                    try:
                        valid_hello = (
                            msg.get("device") == "ECO-DC-ESP32"
                            and int(msg.get("protocol", 0)) == S.FIRMWARE_PROTOCOL
                        )
                    except (TypeError, ValueError):
                        valid_hello = False
                    if valid_hello:
                        self.latest_hello = msg
                        self.ready = True
                        self.error = None
                    else:
                        self.ready = False
                        self.sequence_synced = False
                        self.error = (
                            "The connected board is not running the matching ECO-DC "
                            f"protocol v{S.FIRMWARE_PROTOCOL} firmware. Upload the matching firmware sketch."
                        )

                elif kind == "telemetry" and self.ready:
                    # If the ESP32 was not reset when the COM port reopened, it
                    # may still expect a sequence number higher than this app's
                    # local counter. Sync before the next command is sent.
                    if not self._sync_sequence_from_telemetry(msg):
                        self.ready = False
                        self.sequence_synced = False
                        self.error = f"Protocol v{S.FIRMWARE_PROTOCOL} telemetry is missing a valid last_seq field; no commands will be sent."
                        continue
                    ack = msg.get("ack_seq")
                    if ack is not None:
                        try:
                            ack_value = int(ack)
                            with self._write_lock:
                                if ack_value >= 0:
                                    self.last_ack_seq_seen = max(self.last_ack_seq_seen, ack_value)
                                sent_at = self._sent_at.pop(ack_value, None)
                            if sent_at is not None:
                                msg["serial_latency_ms"] = round(
                                    (time.monotonic() - sent_at) * 1000.0, 2
                                )
                        except (TypeError, ValueError):
                            pass
                    self.latest_telemetry = msg
                    self.log.append(dict(msg))

                # Bound this lookup even if telemetry acknowledgements are missed.
                with self._write_lock:
                    if len(self._sent_at) > 128:
                        for key in sorted(self._sent_at)[:-64]:
                            self._sent_at.pop(key, None)

            except Exception as exc:
                if not self._stop.is_set():
                    self.error = f"Serial reader stopped: {exc}"
                    self.connected = False
                    self.ready = False
                    self.sequence_synced = False
                break

    def suspend_heartbeat(self) -> None:
        """Stop repeating the last armed command after a confirmed hardware fault."""
        with self._write_lock:
            self._heartbeat_enabled = False

    def _send_heartbeat_once(self) -> bool:
        """Repeat the latest armed command with a fresh sequence number.

        Returns True when a packet was sent. A lease is refreshed only by a
        foreground app command, never by this worker, so a frozen/closed app
        cannot keep the hardware armed indefinitely.
        """
        now = time.monotonic()
        with self._write_lock:
            if (not self.connected or not self.ready or not self.sequence_synced
                    or self.ser is None or not self._heartbeat_enabled
                    or not self.last_command or not bool(self.last_command.get("arm"))):
                return False
            if (self._last_app_command_monotonic is None or
                    now - self._last_app_command_monotonic > self.COMMAND_LEASE_S):
                self._heartbeat_enabled = False
                return False

            self._seq += 1
            command = dict(self.last_command)
            command["seq"] = self._seq
            # Keep the ESP32 host watchdog alive through brief UI/network
            # delays, but never continue heating indefinitely from a stale
            # foreground workload command. Once the app has not refreshed
            # control for 2.5 s, heartbeat packets retain the arm/prediction
            # but explicitly remove heater drive until a fresh app command.
            app_command_age = now - self._last_app_command_monotonic
            if app_command_age > self.HEATER_COMMAND_LEASE_S:
                command["heater_pwm_pct"] = 0.0
            payload = (json.dumps(command, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")
            try:
                written = self.ser.write(payload)
                self.ser.flush()
                if written != len(payload):
                    raise TimeoutError(f"Heartbeat write incomplete ({written}/{len(payload)} bytes).")
            except Exception as exc:
                self.error = f"Serial heartbeat failed: {exc}"
                self.connected = False
                self.ready = False
                self.sequence_synced = False
                self._heartbeat_enabled = False
                return False

            self._sent_at[command["seq"]] = now
            self.last_command = command
            return True

    def _heartbeat_worker(self) -> None:
        while not self._heartbeat_stop.wait(self.HEARTBEAT_INTERVAL_S):
            self._send_heartbeat_once()

    def send_command(
        self,
        *,
        elapsed_s: float,
        gpu_power_w: float,
        heater_pwm_pct: float,
        predicted_peak_gpu_c: float | None,
        prediction_window_s: int | None,
        armed: bool,
        prediction_mode: str = "early_window",
    ) -> dict[str, Any] | None:
        if not self.connected or not self.ready or not self.sequence_synced or self.ser is None:
            return None

        elapsed = float(elapsed_s)
        gpu_power = float(gpu_power_w)
        heater_pwm = float(heater_pwm_pct)
        if not all(math.isfinite(value) for value in (elapsed, gpu_power, heater_pwm)):
            raise ValueError("Serial command contains a non-finite numeric value.")
        if elapsed < 0:
            raise ValueError("Elapsed replay time cannot be negative.")
        if gpu_power < 0:
            raise ValueError("GPU power cannot be negative.")
        if not 0.0 <= heater_pwm <= S.HEATER_MAX_PWM_PCT:
            raise ValueError(
                f"Heater PWM must be between 0 and {S.HEATER_MAX_PWM_PCT:.0f}%."
            )
        if predicted_peak_gpu_c is not None:
            prediction = float(predicted_peak_gpu_c)
            if not math.isfinite(prediction) or not -20.0 < prediction < 150.0:
                raise ValueError("Predicted GPU temperature must be between -20 and 150 °C.")
        else:
            prediction = None

        window = int(prediction_window_s or 0)
        if window not in (0, *S.WINDOWS_S):
            raise ValueError("Prediction window is not one of the installed model stages.")

        try:
            # Sequence allocation, JSON serialization and the write share the
            # same lock as telemetry synchronization, preventing a reconnect
            # update from racing with a new command.
            with self._write_lock:
                self._seq += 1
                seq = self._seq
                prediction_ready = (
                    prediction is not None
                    and prediction_mode not in (
                        "waiting_for_first_model",
                        "prediction_stale_failsafe",
                        "disarmed",
                        "waiting",
                    )
                )
                heater_command = heater_pwm if (armed and prediction_ready) else 0.0
                command = {
                    "type": "command",
                    "seq": seq,
                    "elapsed_s": round(elapsed, 2),
                    "gpu_power_w": round(gpu_power, 3),
                    "heater_pwm_pct": round(heater_command, 2),
                    "predicted_peak_gpu_c": round(prediction, 2) if prediction is not None else None,
                    "prediction_window_s": window,
                    "prediction_mode": str(prediction_mode),
                    "arm": bool(armed),
                }
                payload = (json.dumps(command, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")
                written = self.ser.write(payload)
                self.ser.flush()
                if written != len(payload):
                    raise TimeoutError(f"Serial write incomplete ({written}/{len(payload)} bytes).")
                sent_at = time.monotonic()
                self._sent_at[seq] = sent_at
                self.last_command = command
                self._last_app_command_monotonic = sent_at
                self._heartbeat_enabled = bool(armed)
                return command
        except Exception as exc:
            self.error = f"Could not send command: {exc}"
            self.connected = False
            self.ready = False
            self.sequence_synced = False
            return None

    def send_disarm(self) -> dict[str, Any] | None:
        if not self.connected or not self.ready:
            return None
        return self.send_command(
            elapsed_s=0,
            gpu_power_w=0,
            heater_pwm_pct=0,
            predicted_peak_gpu_c=None,
            prediction_window_s=None,
            armed=False,
            prediction_mode="disarmed",
        )

    def telemetry(self, max_age_s: float = S.SERIAL_STALE_S) -> dict[str, Any] | None:
        msg = self.latest_telemetry
        if not msg:
            return None
        try:
            age = time.monotonic() - float(msg.get("_received_monotonic", 0.0))
        except (TypeError, ValueError):
            return None
        if age < 0 or age > max_age_s:
            return None
        return dict(msg)

    def close(self) -> None:
        # Ask the board to disarm before closing when the link is still healthy.
        try:
            if self.connected and self.ready:
                self.send_disarm()
        except Exception:
            pass

        self._stop.set()
        self._heartbeat_stop.set()
        self.suspend_heartbeat()
        self.ready = False
        self.sequence_synced = False
        self.connected = False
        self.connected_at = None
        self.last_rx_monotonic = None
        serial_port = self.ser
        self.ser = None
        self.port = None
        if serial_port is not None:
            try:
                serial_port.close()
            except Exception:
                pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=0.8)
        self._thread = None
        if self._heartbeat_thread and self._heartbeat_thread.is_alive():
            self._heartbeat_thread.join(timeout=0.8)
        self._heartbeat_thread = None
        self.latest_telemetry = None
        self.latest_hello = None
        self.last_command = None
        self._sent_at.clear()
        self._last_app_command_monotonic = None
        self._heartbeat_enabled = False
