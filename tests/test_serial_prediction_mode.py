import json

from src.serial_link import SerialDeviceLink


class DummySerial:
    def __init__(self):
        self.payloads = []

    def write(self, payload):
        self.payloads.append(payload)
        return len(payload)

    def flush(self):
        return None


def test_exclusive_active_model_prediction_is_sent_to_esp32():
    link = SerialDeviceLink()
    fake = DummySerial()
    link.ser = fake
    link.connected = True
    link.ready = True
    link.sequence_synced = True

    sent = link.send_command(
        elapsed_s=40,
        gpu_power_w=100,
        heater_pwm_pct=35,
        predicted_peak_gpu_c=78.5,
        prediction_window_s=30,
        armed=False,
        prediction_mode="exclusive_rolling_window",
    )

    assert sent is not None
    payload = json.loads(fake.payloads[0].decode("utf-8").strip())
    assert payload["prediction_mode"] == "exclusive_rolling_window"
    assert payload["prediction_window_s"] == 30
    assert payload["predicted_peak_gpu_c"] == 78.5
    assert payload["heater_pwm_pct"] == 0.0  # unarmed commands never carry heater duty


def test_serial_link_refuses_heater_command_above_60_percent():
    import pytest

    link = SerialDeviceLink()
    fake = DummySerial()
    link.ser = fake
    link.connected = True
    link.ready = True
    link.sequence_synced = True

    with pytest.raises(ValueError, match="between 0 and 60%"):
        link.send_command(
            elapsed_s=1,
            gpu_power_w=100,
            heater_pwm_pct=60.1,
            predicted_peak_gpu_c=None,
            prediction_window_s=None,
            armed=True,
        )

    assert fake.payloads == []


def test_serial_link_disarm_sends_zero_heater_and_arm_false():
    link = SerialDeviceLink()
    fake = DummySerial()
    link.ser = fake
    link.connected = True
    link.ready = True
    link.sequence_synced = True

    result = link.send_disarm()
    payload = json.loads(fake.payloads[0].decode("utf-8").strip())

    assert result is not None
    assert payload["arm"] is False
    assert payload["heater_pwm_pct"] == 0.0


def test_serial_sequence_synchronizes_after_reconnect():
    link = SerialDeviceLink()
    fake = DummySerial()
    link.ser = fake
    link.connected = True
    link.ready = True
    link.sequence_synced = True

    assert link._sync_sequence_from_telemetry({"last_seq": 42}) is True
    assert link.sequence_synced is True
    sent = link.send_command(
        elapsed_s=1,
        gpu_power_w=20,
        heater_pwm_pct=0,
        predicted_peak_gpu_c=None,
        prediction_window_s=None,
        armed=False,
    )

    assert sent is not None
    assert sent["seq"] == 43


def test_serial_sequence_does_not_move_backwards_from_device_telemetry():
    link = SerialDeviceLink()
    link._seq = 50
    link._sync_sequence_from_telemetry({"last_seq": 12})
    assert link._seq == 50


def test_serial_link_blocks_commands_until_first_v7_telemetry_sync():
    link = SerialDeviceLink()
    fake = DummySerial()
    link.ser = fake
    link.connected = True
    link.ready = True
    link.sequence_synced = False

    result = link.send_command(
        elapsed_s=1,
        gpu_power_w=20,
        heater_pwm_pct=0,
        predicted_peak_gpu_c=None,
        prediction_window_s=None,
        armed=False,
    )

    assert result is None
    assert fake.payloads == []
    assert link._sync_sequence_from_telemetry({"last_seq": -1}) is True
    result = link.send_command(
        elapsed_s=1,
        gpu_power_w=20,
        heater_pwm_pct=0,
        predicted_peak_gpu_c=None,
        prediction_window_s=None,
        armed=False,
    )
    assert result is not None
    assert result["seq"] == 1


def test_armed_command_still_sends_zero_heater_pwm_before_first_prediction():
    link = SerialDeviceLink()
    fake = DummySerial()
    link.ser = fake
    link.connected = True
    link.ready = True
    link.sequence_synced = True

    sent = link.send_command(
        elapsed_s=5,
        gpu_power_w=90,
        heater_pwm_pct=42,
        predicted_peak_gpu_c=None,
        prediction_window_s=10,
        armed=True,
        prediction_mode="waiting_for_first_model",
    )
    payload = json.loads(fake.payloads[0].decode("utf-8").strip())
    assert sent is not None
    assert payload["arm"] is True
    assert payload["predicted_peak_gpu_c"] is None
    assert payload["heater_pwm_pct"] == 0.0


def test_armed_command_sends_mapped_heater_pwm_only_with_valid_prediction():
    link = SerialDeviceLink()
    fake = DummySerial()
    link.ser = fake
    link.connected = True
    link.ready = True
    link.sequence_synced = True

    sent = link.send_command(
        elapsed_s=10,
        gpu_power_w=90,
        heater_pwm_pct=42,
        predicted_peak_gpu_c=62.5,
        prediction_window_s=10,
        armed=True,
        prediction_mode="exclusive_rolling_window",
    )
    payload = json.loads(fake.payloads[0].decode("utf-8").strip())
    assert sent is not None
    assert payload["heater_pwm_pct"] == 42.0
    assert payload["predicted_peak_gpu_c"] == 62.5


def test_stale_prediction_never_sends_nonzero_heater_pwm():
    link = SerialDeviceLink()
    fake = DummySerial()
    link.ser = fake
    link.connected = True
    link.ready = True
    link.sequence_synced = True

    link.send_command(
        elapsed_s=40,
        gpu_power_w=90,
        heater_pwm_pct=42,
        predicted_peak_gpu_c=None,
        prediction_window_s=30,
        armed=True,
        prediction_mode="prediction_stale_failsafe",
    )
    payload = json.loads(fake.payloads[0].decode("utf-8").strip())
    assert payload["heater_pwm_pct"] == 0.0


def test_waiting_mode_never_sends_heater_pwm_even_if_prediction_value_is_supplied():
    link = SerialDeviceLink()
    fake = DummySerial()
    link.ser = fake
    link.connected = True
    link.ready = True
    link.sequence_synced = True

    link.send_command(
        elapsed_s=5,
        gpu_power_w=90,
        heater_pwm_pct=55,
        predicted_peak_gpu_c=60.0,
        prediction_window_s=10,
        armed=True,
        prediction_mode="waiting_for_first_model",
    )
    payload = json.loads(fake.payloads[0].decode("utf-8").strip())
    assert payload["heater_pwm_pct"] == 0.0


def test_serial_connect_waits_for_v7_hello_and_sequence_telemetry(monkeypatch):
    import sys
    import time
    import types

    hello = {"type": "hello", "device": "ECO-DC-ESP32", "protocol": 7}
    telemetry = {
        "type": "telemetry", "last_seq": -1, "ack_seq": -1,
        "sensor_ok": True, "sensor_temp_c": 26.0,
        "fan_pwm_applied_pct": 0.0, "heater_pwm_applied_pct": 0.0,
    }

    class FakeSerial:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.port = None
            self.dtr = None
            self.rts = None
            self.lines = [
                (json.dumps(hello) + "\n").encode(),
                (json.dumps(telemetry) + "\n").encode(),
            ]
            self.payloads = []
            self.is_open = False

        def open(self):
            self.is_open = True

        def readline(self):
            if self.lines:
                return self.lines.pop(0)
            time.sleep(0.01)
            return b""

        def write(self, payload):
            self.payloads.append(payload)
            return len(payload)

        def flush(self):
            return None

        def close(self):
            self.is_open = False

    instance = None

    def serial_factory(**kwargs):
        nonlocal instance
        instance = FakeSerial(**kwargs)
        return instance

    serial_module = types.ModuleType("serial")
    serial_module.Serial = serial_factory
    monkeypatch.setitem(sys.modules, "serial", serial_module)

    link = SerialDeviceLink()
    link.connect("COM7", 115200)
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline and not (link.ready and link.sequence_synced):
        time.sleep(0.01)

    assert instance is not None
    assert instance.port == "COM7"
    assert instance.kwargs["port"] is None
    assert instance.dtr is False
    assert instance.rts is False
    assert link.ready is True
    assert link.sequence_synced is True
    assert link.latest_telemetry["last_seq"] == -1
    link.close()


def test_serial_connect_reports_busy_com_port(monkeypatch):
    import sys
    import types
    import pytest

    class BusySerial:
        def __init__(self, **kwargs):
            self.port = None
            self.dtr = False
            self.rts = False

        def open(self):
            raise OSError("could not open port COM7: Access is denied")

        def close(self):
            return None

    serial_module = types.ModuleType("serial")
    serial_module.Serial = BusySerial
    monkeypatch.setitem(sys.modules, "serial", serial_module)

    link = SerialDeviceLink()
    with pytest.raises(RuntimeError, match="Close Arduino Serial Monitor/Plotter"):
        link.connect("COM7", 115200)
    assert link.connected is False
    assert link.ready is False
    assert link.ser is None


def test_armed_link_repeats_last_command_with_new_sequence_for_short_hiccups():
    import time

    link = SerialDeviceLink()
    fake = DummySerial()
    link.ser = fake
    link.connected = True
    link.ready = True
    link.sequence_synced = True

    first = link.send_command(
        elapsed_s=12,
        gpu_power_w=85,
        heater_pwm_pct=30,
        predicted_peak_gpu_c=62.0,
        prediction_window_s=10,
        armed=True,
        prediction_mode="exclusive_rolling_window",
    )
    assert first is not None
    assert link._send_heartbeat_once() is True
    assert len(fake.payloads) == 2
    repeated = json.loads(fake.payloads[1].decode("utf-8").strip())
    assert repeated["seq"] == first["seq"] + 1
    assert repeated["arm"] is True
    assert repeated["heater_pwm_pct"] == 30.0


def test_keepalive_removes_heater_drive_when_foreground_command_is_stale():
    import time

    link = SerialDeviceLink()
    fake = DummySerial()
    link.ser = fake
    link.connected = True
    link.ready = True
    link.sequence_synced = True
    first = link.send_command(
        elapsed_s=12, gpu_power_w=85, heater_pwm_pct=30,
        predicted_peak_gpu_c=62.0, prediction_window_s=10,
        armed=True, prediction_mode="exclusive_rolling_window",
    )
    assert first is not None
    link._last_app_command_monotonic = time.monotonic() - link.HEATER_COMMAND_LEASE_S - 0.1
    assert link._send_heartbeat_once() is True
    repeated = json.loads(fake.payloads[-1].decode("utf-8").strip())
    assert repeated["arm"] is True
    assert repeated["heater_pwm_pct"] == 0.0
    assert repeated["predicted_peak_gpu_c"] == 62.0
    assert link._heartbeat_enabled is True


def test_keepalive_expires_when_foreground_application_stops_refreshing():
    import time

    link = SerialDeviceLink()
    fake = DummySerial()
    link.ser = fake
    link.connected = True
    link.ready = True
    link.sequence_synced = True
    link.send_command(
        elapsed_s=12, gpu_power_w=85, heater_pwm_pct=30,
        predicted_peak_gpu_c=62.0, prediction_window_s=10,
        armed=True, prediction_mode="exclusive_rolling_window",
    )
    link._last_app_command_monotonic = time.monotonic() - link.COMMAND_LEASE_S - 0.1
    assert link._send_heartbeat_once() is False
    assert len(fake.payloads) == 1
    assert link._heartbeat_enabled is False


def test_disarm_disables_background_keepalive():
    link = SerialDeviceLink()
    fake = DummySerial()
    link.ser = fake
    link.connected = True
    link.ready = True
    link.sequence_synced = True
    link.send_command(
        elapsed_s=12, gpu_power_w=85, heater_pwm_pct=30,
        predicted_peak_gpu_c=62.0, prediction_window_s=10,
        armed=True, prediction_mode="exclusive_rolling_window",
    )
    link.send_disarm()
    assert link._heartbeat_enabled is False
    before = len(fake.payloads)
    assert link._send_heartbeat_once() is False
    assert len(fake.payloads) == before


def test_background_heartbeat_uses_command_packet_accepted_by_firmware():
    import json

    link = SerialDeviceLink()
    fake = DummySerial()
    link.ser = fake
    link.connected = True
    link.ready = True
    link.sequence_synced = True

    sent = link.send_command(
        elapsed_s=12, gpu_power_w=85, heater_pwm_pct=30,
        predicted_peak_gpu_c=62.0, prediction_window_s=10,
        armed=True, prediction_mode="exclusive_rolling_window",
    )
    assert sent is not None
    assert link._send_heartbeat_once() is True
    heartbeat = json.loads(fake.payloads[-1].decode("utf-8").strip())
    assert heartbeat["type"] == "command"
    assert heartbeat["seq"] == sent["seq"] + 1
    assert {"elapsed_s", "gpu_power_w", "heater_pwm_pct", "arm"}.issubset(heartbeat)


def test_host_watchdog_is_longer_than_four_heartbeat_intervals():
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    firmware = (root / "firmware" / "esp32" / "ECO_DC_ESP32.ino").read_text(encoding="utf-8")
    watchdog = int(re.search(r"HOST_WATCHDOG_MS = (\d+)", firmware).group(1))
    assert watchdog >= int(SerialDeviceLink.HEARTBEAT_INTERVAL_S * 1000 * 4)
    assert SerialDeviceLink.COMMAND_LEASE_S == 10.0
    assert SerialDeviceLink.HEATER_COMMAND_LEASE_S == 2.5
