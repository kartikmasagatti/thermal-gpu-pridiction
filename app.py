from __future__ import annotations

import hashlib
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from config import settings as S
from src.data_pipeline import DataFileError, auto_map_columns, prepare_job, read_csv_bytes
from src.power_mapping import heater_command_from_gpu_power
from src.predictor import XGBoostPredictor
from src.prediction_schedule import latest_window, model_to_run_at, select_active_window
from src.serial_link import SerialDeviceLink
from src.safety_policy import can_clear_recovered_fault as can_clear_recovered_fault_policy

ROOT = Path(__file__).resolve().parent

st.set_page_config(
    page_title="ECO-DC | GPU Thermal Control",
    page_icon="🌡️",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# Explicit foreground/background colours prevent invisible metric values when a
# browser or a user's Streamlit preference is set to dark mode.
st.markdown(
    """
    <style>
    :root {
      color-scheme: light;
      --eco-ink: #172b3a;
      --eco-muted: #526575;
      --eco-border: #d8e2e9;
      --eco-panel: #ffffff;
      --eco-page: #f3f6f8;
      --eco-teal: #087e70;
      --eco-teal-dark: #06665c;
      --eco-blue: #2463a6;
    }
    html, body, [data-testid="stAppViewContainer"], .stApp {
      background: var(--eco-page) !important;
      color: var(--eco-ink) !important;
    }
    [data-testid="stHeader"] { background: rgba(243,246,248,.96) !important; }
    [data-testid="stToolbar"] { right: 1rem; }
    .block-container {
      max-width: 1460px;
      padding: 1.45rem 2rem 3rem;
    }
    h1, h2, h3, h4, p, li, label, span, div {
      text-rendering: optimizeLegibility;
    }
    h1, h2, h3 { color: var(--eco-ink) !important; letter-spacing: -0.02em; }
    h1 { font-size: clamp(1.75rem, 3vw, 2.35rem) !important; font-weight: 750 !important; }
    h2 { font-size: 1.35rem !important; font-weight: 700 !important; }
    h3 { font-size: 1.08rem !important; font-weight: 700 !important; }
    p, li, label, [data-testid="stMarkdownContainer"] { color: var(--eco-ink); }
    [data-testid="stCaptionContainer"], .eco-muted { color: var(--eco-muted) !important; }
    [data-testid="stMetric"] {
      background: var(--eco-panel) !important;
      border: 1px solid var(--eco-border) !important;
      border-radius: 13px !important;
      padding: 0.85rem 1rem !important;
      min-height: 105px;
      box-shadow: 0 2px 8px rgba(25, 46, 60, .045);
      overflow: hidden;
    }
    [data-testid="stMetricLabel"], [data-testid="stMetricLabel"] * {
      color: #536777 !important;
      font-size: .83rem !important;
      font-weight: 650 !important;
      line-height: 1.3 !important;
    }
    [data-testid="stMetricValue"], [data-testid="stMetricValue"] * {
      color: #132b3b !important;
      font-size: clamp(1.25rem, 2vw, 1.8rem) !important;
      font-weight: 760 !important;
      line-height: 1.2 !important;
      overflow-wrap: anywhere !important;
      word-break: normal !important;
    }
    [data-testid="stMetricDelta"], [data-testid="stMetricDelta"] * {
      color: #526575 !important;
    }
    [data-testid="stVerticalBlockBorderWrapper"] > div {
      border-color: var(--eco-border) !important;
      border-radius: 15px !important;
      background: rgba(255,255,255,.78) !important;
    }
    [data-testid="stButton"] > button {
      min-height: 2.65rem;
      border-radius: 9px;
      font-weight: 650;
      border: 1px solid #cbd7df;
      color: #1b3545;
      background: #ffffff;
    }
    [data-testid="stButton"] > button[kind="primary"],
    [data-testid="stBaseButton-primary"] {
      color: #ffffff !important;
      background: var(--eco-teal) !important;
      border-color: var(--eco-teal) !important;
    }
    [data-testid="stButton"] > button:disabled {
      color: #8695a1 !important;
      background: #edf1f4 !important;
      border-color: #dce4e9 !important;
    }
    [data-testid="stSelectbox"] label, [data-testid="stNumberInput"] label,
    [data-testid="stFileUploader"] label, [data-testid="stCheckbox"] label {
      color: #334b5b !important;
      font-weight: 620 !important;
    }
    [data-testid="stSelectbox"] div[data-baseweb="select"] > div,
    [data-testid="stNumberInput"] input {
      background: #ffffff !important;
      color: #172b3a !important;
      border-color: #cbd7df !important;
      border-radius: 9px !important;
    }
    [data-testid="stFileUploaderDropzone"] {
      background: #ffffff !important;
      border: 1px dashed #9eb2c0 !important;
      border-radius: 12px !important;
    }
    [data-testid="stFileUploaderDropzone"] * { color: #30495a !important; }
    [data-testid="stAlert"] {
      border-radius: 11px !important;
      border: 1px solid #dbe4ea !important;
    }
    [data-testid="stDataFrame"] {
      border: 1px solid var(--eco-border);
      border-radius: 10px;
      overflow: hidden;
      background: #ffffff;
    }
    [data-testid="stExpander"] {
      border: 1px solid var(--eco-border) !important;
      border-radius: 11px !important;
      background: #ffffff !important;
    }
    hr { border-color: #dbe4e9 !important; }
    .eco-hero {
      background: linear-gradient(112deg, #113b4a 0%, #12695f 100%);
      border-radius: 17px;
      padding: 1.25rem 1.45rem;
      margin: .15rem 0 1.15rem;
      color: #ffffff !important;
      box-shadow: 0 5px 18px rgba(15, 55, 66, .13);
    }
    .eco-hero-title { color: #ffffff !important; font-size: 1.72rem; font-weight: 780; line-height: 1.2; }
    .eco-hero-sub { color: #e1f1ef !important; font-size: .96rem; margin-top: .38rem; line-height: 1.5; }
    .eco-step { color: #087e70 !important; font-size: .76rem; font-weight: 800; letter-spacing: .08em; text-transform: uppercase; }
    .eco-status {
      display: inline-block; border-radius: 999px; padding: .30rem .68rem;
      font-size: .78rem; font-weight: 750; background: #e4f4ef; color: #086b5f;
      border: 1px solid #b8e0d4;
    }
    .eco-status-off { background: #eef2f5; color: #516474; border-color: #d4dfe6; }
    .eco-footnote { color: #526575 !important; font-size: .82rem; line-height: 1.48; }
    @media (max-width: 900px) {
      .block-container { padding: 1rem .85rem 2rem; }
      .eco-hero { padding: 1.05rem; }
      [data-testid="stMetric"] { min-height: 92px; padding: .7rem .8rem !important; }
    }
    </style>
    """,
    unsafe_allow_html=True,
)


@st.cache_resource(show_spinner="Loading the nine trained XGBoost models…")
def load_predictor():
    return XGBoostPredictor(model_root=ROOT / "models")


def init_state():
    if "device_link" not in st.session_state:
        st.session_state.device_link = SerialDeviceLink()
    defaults = {
        "upload_hash": None,
        "raw_df": None,
        "raw_name": None,
        "auto_mapping": None,
        "prepared_job": None,
        "running": False,
        "device_armed": False,
        "safety_confirmed": False,
        "row_index": 0,
        "buffer": [],
        "active_model_window": None,
        "prediction_history": [],  # One prediction per 10s tick from the single active model
        "latest_prediction": None,
        "latest_prediction_window": None,
        "latest_prediction_model": None,
        "latest_prediction_elapsed_s": None,
        "latest_prediction_input_start_s": None,
        "latest_prediction_input_end_s": None,
        "replay_history": [],
        "telemetry_history": [],
        "telemetry_first_rx": None,
        "last_telemetry_rx": None,
        "last_command_seq": None,
        "latest_row": None,
        "last_error": None,
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


init_state()
link: SerialDeviceLink = st.session_state.device_link


def disarm_device():
    """Send an explicit operator/normal-stop disarm command to the ESP32."""
    st.session_state.device_armed = False
    try:
        sent = link.send_disarm()
        if sent is None:
            st.session_state.last_error = (
                "The ESP32 disarm command was not confirmed as sent. Do not assume the "
                "hardware is disarmed; check the live telemetry and USB connection."
            )
        else:
            st.session_state.last_command_seq = int(sent.get("seq", -1))
            st.session_state.last_error = None
    except Exception as exc:
        st.session_state.last_error = f"Could not send ESP32 disarm command: {exc}"


def stop_device_locally():
    """Drop the PC arm request and stop keepalives without clearing a fault latch."""
    st.session_state.device_armed = False
    link.suspend_heartbeat()


def reset_replay():
    disarm_device()
    st.session_state.running = False
    st.session_state.row_index = 0
    st.session_state.buffer = []
    st.session_state.active_model_window = None
    st.session_state.prediction_history = []
    st.session_state.latest_prediction = None
    st.session_state.latest_prediction_window = None
    st.session_state.latest_prediction_model = None
    st.session_state.latest_prediction_elapsed_s = None
    st.session_state.latest_prediction_input_start_s = None
    st.session_state.latest_prediction_input_end_s = None
    st.session_state.replay_history = []
    st.session_state.telemetry_history = []
    st.session_state.telemetry_first_rx = None
    st.session_state.last_telemetry_rx = None
    st.session_state.last_command_seq = None
    st.session_state.latest_row = None
    st.session_state.last_error = None


def run_one_second():
    """Replay one bin; run only the currently active, longest-eligible model."""
    job = st.session_state.prepared_job
    if job is None:
        return
    idx = st.session_state.row_index
    if idx >= len(job.rows):
        st.session_state.running = False
        disarm_device()
        return

    row = job.rows[idx]
    elapsed = float(row["elapsed_s"])
    st.session_state.buffer.append({k: row[k] for k in S.FEATURE_KEYS})
    # The longest supported model needs 600 one-second records at most.
    st.session_state.buffer = st.session_state.buffer[-max(S.WINDOWS_S):]
    completed_seconds = idx + 1  # Number of completed one-second bins, 1-based.

    supported_windows = [w for w in S.WINDOWS_S if w <= job.duration_s]
    active_window = select_active_window(completed_seconds, supported_windows)
    previous_active_window = st.session_state.active_model_window

    # When a longer model reaches its threshold, it takes over immediately.
    # Clear the shorter model's forecast before the new model's first inference
    # so a failed inference cannot leave the old model controlling the ESP32.
    if active_window != previous_active_window:
        st.session_state.active_model_window = active_window
        st.session_state.latest_prediction = None
        st.session_state.latest_prediction_window = active_window
        st.session_state.latest_prediction_model = (
            f"{active_window}s XGBoost" if active_window is not None else None
        )
        st.session_state.latest_prediction_elapsed_s = None
        st.session_state.latest_prediction_input_start_s = None
        st.session_state.latest_prediction_input_end_s = None

    prediction_updated = False
    model_window_to_run = model_to_run_at(
        completed_seconds,
        supported_windows,
        interval_s=S.PREDICTION_INTERVAL_S,
    )
    if model_window_to_run is not None:
        # This can only be the single active (longest eligible) model.
        active_window = model_window_to_run
        window_rows = latest_window(st.session_state.buffer, active_window)
        if len(window_rows) != active_window:
            st.session_state.latest_prediction = None
            st.session_state.last_error = (
                f"{active_window}s model requires {active_window} recent one-second rows; "
                f"only {len(window_rows)} are available."
            )
        else:
            try:
                predictor = load_predictor()
                prediction, feature_summary = predictor.predict(window_rows, active_window)
                input_start = completed_seconds - active_window + 1
                input_end = completed_seconds
                prediction_record = {
                    "elapsed_s": int(completed_seconds),
                    "model_window_s": int(active_window),
                    "window_start_s": int(input_start),
                    "window_end_s": int(input_end),
                    "input_range": f"{input_start}–{input_end} s",
                    "input_rows": int(len(window_rows)),
                    "predicted_peak_gpu_c": float(prediction),
                    "inference_ms": float(getattr(predictor, "last_inference_ms", 0.0)),
                    "Model": f"{active_window}s XGBoost (active)",
                    "Prediction at": f"{completed_seconds} s",
                    "Input data": f"{input_start}–{input_end} s",
                    "Predicted GPU peak": f"{float(prediction):.2f} °C",
                    "Feature summary": feature_summary,
                }
                st.session_state.latest_prediction = float(prediction)
                st.session_state.latest_prediction_window = int(active_window)
                st.session_state.latest_prediction_model = f"{active_window}s XGBoost"
                st.session_state.latest_prediction_elapsed_s = int(completed_seconds)
                st.session_state.latest_prediction_input_start_s = int(input_start)
                st.session_state.latest_prediction_input_end_s = int(input_end)
                st.session_state.prediction_history.append(prediction_record)
                st.session_state.prediction_history = st.session_state.prediction_history[-50000:]
                st.session_state.last_error = None
                prediction_updated = True
            except Exception as exc:
                # Do not fall back to a shorter-window model or keep a prior
                # forecast after the active model fails to refresh.
                st.session_state.latest_prediction = None
                st.session_state.latest_prediction_elapsed_s = None
                st.session_state.latest_prediction_input_start_s = None
                st.session_state.latest_prediction_input_end_s = None
                st.session_state.last_error = (
                    f"Active {active_window}s model failed at {completed_seconds}s: {exc}"
                )

    active_prediction = st.session_state.latest_prediction
    active_prediction_window = st.session_state.active_model_window
    active_prediction_elapsed = st.session_state.latest_prediction_elapsed_s
    active_prediction_age = (
        completed_seconds - active_prediction_elapsed
        if active_prediction_elapsed is not None else None
    )
    active_prediction_mode = "exclusive_rolling_window"
    if active_prediction is None:
        active_prediction_mode = (
            "prediction_stale_failsafe" if active_window is not None
            else "waiting_for_first_model"
        )
    elif active_prediction_age is not None and active_prediction_age > 2 * S.PREDICTION_INTERVAL_S:
        active_prediction = None
        active_prediction_mode = "prediction_stale_failsafe"

    power_cmd = heater_command_from_gpu_power(
        row["power_draw_w"], job.power_min_w, job.power_max_w
    )

    fault_states = {
        "SENSOR_FAULT_FAILSAFE", "RIG_OVER_TEMP_LOCKOUT",
        "HOST_TIMEOUT_FAILSAFE", "FAN_TACH_FAILSAFE",
        "PWM_INIT_FAILSAFE", "REARM_REQUIRED", "FIRMWARE_FAULT",
    }
    prior_telem = link.telemetry(max_age_s=S.SERIAL_STALE_S) if link.connected and link.ready else None
    hardware_blocked = False
    telemetry_degraded = bool(link.connected and link.ready and prior_telem is None)
    sensor_degraded = bool(prior_telem and prior_telem.get("sensor_degraded"))
    if link.connected and link.ready and prior_telem is not None:
        if (
            prior_telem.get("safety_state") in fault_states
            or not bool(prior_telem.get("sensor_ok"))
            or bool(prior_telem.get("requires_rearm"))
        ):
            # A confirmed hardware fault must remain latched until the operator
            # explicitly clears it after physical feedback has recovered.
            stop_device_locally()
            link.suspend_heartbeat()
            hardware_blocked = True

    sent_cmd = None
    if link.connected and link.ready and not hardware_blocked:
        # If telemetry packets are briefly delayed, keep the command watchdog
        # alive but remove heater drive until fresh physical feedback returns.
        heater_command_pct = (
            0.0 if (telemetry_degraded or sensor_degraded)
            else power_cmd["heater_pwm_pct"]
        )
        sent_cmd = link.send_command(
            elapsed_s=elapsed,
            gpu_power_w=row["power_draw_w"],
            heater_pwm_pct=heater_command_pct,
            predicted_peak_gpu_c=active_prediction,
            prediction_window_s=active_prediction_window,
            armed=bool(st.session_state.device_armed),
            prediction_mode=active_prediction_mode,
        )
        if sent_cmd is None:
            stop_device_locally()
            hardware_blocked = True
            st.session_state.last_error = "Serial command could not be sent. ESP32 watchdog will place outputs in the safe state."
        else:
            st.session_state.last_command_seq = int(sent_cmd.get("seq", -1))

    st.session_state.latest_row = {
        "elapsed_s": float(completed_seconds),
        "gpu_power_w": row["power_draw_w"],
        "current_gpu_temp_c": row["temp_gpu_c"],
        "heater_pwm_pct": power_cmd["heater_pwm_pct"],  # workload-mapped request
        "heater_pwm_sent_pct": float(sent_cmd["heater_pwm_pct"]) if sent_cmd else 0.0,
        "heater_target_w": power_cmd["heater_target_w"],
        "predicted_peak_gpu_c": active_prediction,
        "prediction_window_s": active_prediction_window,
        "prediction_model": st.session_state.latest_prediction_model,
        "prediction_input_start_s": st.session_state.latest_prediction_input_start_s,
        "prediction_input_end_s": st.session_state.latest_prediction_input_end_s,
        "prediction_mode": active_prediction_mode,
        "prediction_age_s": active_prediction_age,
        "prediction_updated": prediction_updated,
        "active_model_due": model_window_to_run is not None,
        "command_sent": sent_cmd is not None,
        "command_seq": sent_cmd.get("seq") if sent_cmd else None,
        "telemetry_degraded": telemetry_degraded,
        "sensor_degraded": sensor_degraded,
    }
    st.session_state.replay_history.append(dict(st.session_state.latest_row))
    st.session_state.replay_history = st.session_state.replay_history[-20000:]
    st.session_state.row_index += 1

    telem = link.telemetry(max_age_s=S.SERIAL_STALE_S) if link.connected and link.ready else None
    if telem and (
        telem.get("safety_state") in fault_states
        or not bool(telem.get("sensor_ok"))
        or bool(telem.get("requires_rearm"))
    ):
        stop_device_locally()
        hardware_blocked = True

    if st.session_state.row_index >= len(job.rows):
        st.session_state.running = False
        if hardware_blocked:
            stop_device_locally()
        else:
            disarm_device()


def record_telemetry_sample(telem: dict | None) -> None:
    """Keep a time series of ESP32 feedback for live hardware charts."""
    if not telem:
        return
    received = telem.get("_received_monotonic")
    if received is None or received == st.session_state.last_telemetry_rx:
        return
    try:
        received = float(received)
    except (TypeError, ValueError):
        return
    if st.session_state.telemetry_first_rx is None:
        st.session_state.telemetry_first_rx = received
    st.session_state.last_telemetry_rx = received
    sample = {
        "elapsed_s": round(received - float(st.session_state.telemetry_first_rx), 2),
        "sensor_temp_c": telem.get("sensor_temp_c"),
        "fan_pwm_applied_pct": telem.get("fan_pwm_applied_pct"),
        "heater_pwm_applied_pct": telem.get("heater_pwm_applied_pct"),
        "heater_power_est_w": telem.get("heater_power_est_w"),
        "fan_rpm": telem.get("fan_rpm"),
        "tier": telem.get("tier"),
        "safety_state": telem.get("safety_state"),
    }
    st.session_state.telemetry_history.append(sample)
    st.session_state.telemetry_history = st.session_state.telemetry_history[-1800:]


# ---------------------------- Header ----------------------------
st.markdown(
    """
    <div class="eco-hero">
      <div class="eco-hero-title">ECO-DC · GPU Thermal Control</div>
      <div class="eco-hero-sub">Upload NVIDIA telemetry → replay at 1 Hz → staged XGBoost model takeover with a 10-second refresh → control heater and ESP32 fan → monitor live feedback.</div>
    </div>
    """,
    unsafe_allow_html=True,
)

# ------------------------- 1. Connection -------------------------
@st.fragment(run_every=0.25)
def device_panel():
    st.markdown('<div class="eco-step">01 · Hardware link</div>', unsafe_allow_html=True)
    st.subheader("ESP32 connection")
    # Align the action buttons with the bottom of the labelled COM-port selector.
    # This prevents the buttons sitting level with the selectbox label on Windows.
    c1, c2, c3 = st.columns([2.2, 1.15, 1.35], vertical_alignment="bottom")
    ports = SerialDeviceLink.list_ports()
    port_options = ports or ["No COM port detected"]
    # A USB unplug/replug can remove the prior COM port while the Streamlit
    # widget still holds its old value. Clear that stale selection before render.
    if st.session_state.get("selected_com_port") not in port_options:
        st.session_state.pop("selected_com_port", None)
    selected_port = c1.selectbox(
        "ESP32 USB / COM port",
        options=port_options,
        key="selected_com_port",
        help="Connect the ESP32 by USB first. Close Arduino Serial Monitor/Plotter. The board must run protocol v7 firmware.",
    )
    if c2.button("Connect", disabled=(not ports), use_container_width=True, type="primary"):
        try:
            st.session_state.device_armed = False
            st.session_state.safety_confirmed = False
            link.connect(selected_port, S.BAUD_RATE)
            st.session_state.last_command_seq = None
            st.success(f"Opened {selected_port}. Waiting for protocol v{S.FIRMWARE_PROTOCOL} hello and telemetry…")
        except Exception as exc:
            st.error(str(exc))
    if c3.button("Disconnect", disabled=not link.connected, use_container_width=True):
        disarm_device()
        link.close()
        st.session_state.device_armed = False
        st.session_state.safety_confirmed = False
        st.rerun()

    if not link.connected or not link.ready:
        # Never preserve an armed state across USB loss or protocol mismatch.
        st.session_state.device_armed = False
        link.suspend_heartbeat()

    telem = link.telemetry(max_age_s=S.SERIAL_STALE_S) if link.connected and link.ready else None
    record_telemetry_sample(telem)
    status_cols = st.columns([1, 3])
    if link.connected and link.ready and not link.sequence_synced:
        status_cols[0].markdown('<span class="eco-status eco-status-off">● SYNCHRONIZING</span>', unsafe_allow_html=True)
        status_cols[1].markdown('<span class="eco-footnote">Protocol v7 hello received; waiting for telemetry sequence synchronization. No actuator commands are sent yet.</span>', unsafe_allow_html=True)
    elif link.connected and link.ready and telem:
        status_cols[0].markdown('<span class="eco-status">● ESP32 ONLINE · TELEMETRY LIVE</span>', unsafe_allow_html=True)
        status_cols[1].markdown(f'<span class="eco-footnote">Firmware protocol v7 · Port {link.port} · {S.BAUD_RATE:,} baud · Fresh sensor/PWM feedback received</span>', unsafe_allow_html=True)
    elif link.connected and link.ready:
        status_cols[0].markdown('<span class="eco-status eco-status-off">● CONNECTED · NO FRESH TELEMETRY</span>', unsafe_allow_html=True)
        status_cols[1].markdown(f'<span class="eco-footnote">Protocol v7 handshake succeeded on {link.port}, but no current telemetry packet is available.</span>', unsafe_allow_html=True)
    elif link.connected:
        status_cols[0].markdown('<span class="eco-status eco-status-off">● WAITING</span>', unsafe_allow_html=True)
        if link.error:
            status_cols[1].warning(link.error)
        elif (link.connection_age_s or 0) > 10:
            status_cols[1].warning(
                "No protocol-v7 hello received after 10 seconds. Upload the v7 ESP32 sketch, "
                "confirm 115200 baud, and close Arduino Serial Monitor/Plotter or other COM-port apps."
            )
        else:
            status_cols[1].markdown('<span class="eco-footnote">COM port opened; waiting for the ESP32 to reboot and send its protocol-v7 hello.</span>', unsafe_allow_html=True)
    elif link.error:
        status_cols[0].markdown('<span class="eco-status eco-status-off">● ERROR</span>', unsafe_allow_html=True)
        status_cols[1].error(link.error)
    else:
        status_cols[0].markdown('<span class="eco-status eco-status-off">● OFFLINE</span>', unsafe_allow_html=True)
        status_cols[1].markdown('<span class="eco-footnote">Offline analysis is available. COM-port detection refreshes automatically. If no port appears, reconnect the USB cable; close Arduino Serial Monitor/Plotter and other serial apps.</span>', unsafe_allow_html=True)

    if telem:
        t1, t2, t3, t4 = st.columns(4)
        t1.metric("ESP32 heatsink temperature", f"{float(telem['sensor_temp_c']):.1f} °C" if telem.get("sensor_temp_c") is not None else "—")
        t2.metric("Fan PWM command · blue wire", f"{float(telem['fan_pwm_applied_pct']):.1f}%" if telem.get("fan_pwm_applied_pct") is not None else "—")
        t3.metric("Heater PWM command · GPIO18", f"{float(telem.get('heater_pwm_applied_pct', 0)):.1f}%")
        t4.metric("Fan tachometer", f"{float(telem['fan_rpm']):,.0f} RPM" if telem.get("fan_rpm") is not None else "—")
        s1, s2, s3, s4 = st.columns(4)
        s1.metric("Cooling tier selected by ESP32", str(telem.get("tier", "—")))
        sensor_status = (
            "RETRYING · HEATER OFF" if telem.get("sensor_degraded")
            else ("OK" if telem.get("sensor_ok")
                  else ("STARTING" if telem.get("safety_state") == "SENSOR_STARTUP" else "FAULT"))
        )
        s2.metric("DS18B20 sensor", sensor_status)
        fan_demand_active = bool(telem.get("fan_demand_active", False))
        if not fan_demand_active:
            fan_status = "IDLE · NO PULSES EXPECTED"
        elif telem.get("fan_ok"):
            fan_status = "OK"
        elif telem.get("safety_state") == "FAN_SPINUP":
            fan_status = "STARTING"
        else:
            fan_status = "CHECKING / NO RPM"
        s3.metric("Fan tachometer", fan_status)
        hardware_state = (
            "ARMED" if telem.get("armed")
            else ("DISARMED · SAFETY LOCK" if telem.get("requires_rearm") else "DISARMED")
        )
        s4.metric("Hardware state", hardware_state)
        if telem.get("pwm_init_ok") is False:
            st.error(
                "ESP32 PWM initialization failed. Fan output is released for full-speed fail-safe, "
                "heater remains OFF. Check the selected ESP32 board/core and LEDC setup."
            )
        if telem.get("sensor_degraded"):
            st.warning("The DS18B20 returned a temporary invalid sample. Heater PWM is temporarily forced to 0% while the ESP32 retries; a persistent fault will trigger the independent software fail-safe.")
        sample_age = telem.get("sensor_sample_age_ms")
        sample_age_text = f"{int(sample_age)} ms" if sample_age is not None else "not available"
        serial_latency = telem.get("serial_latency_ms")
        serial_latency_text = f"{float(serial_latency):.1f} ms" if serial_latency is not None else "awaiting acknowledgement"
        st.caption(f"Last valid DS18B20 sample: {sample_age_text} ago · PC/ESP32 command acknowledgement: {serial_latency_text}")
        safety_state = str(telem.get("safety_state", "UNKNOWN"))
        safety_reason = str(telem.get("reason", "No firmware explanation received."))
        if telem.get("requires_rearm") or safety_state.endswith("FAILSAFE") or safety_state == "RIG_OVER_TEMP_LOCKOUT":
            st.error(f"ESP32 safety state: {safety_state} — {safety_reason}")
        elif safety_state in ("SENSOR_RETRY", "FAN_SPINUP", "SENSOR_STARTUP", "WAITING_FOR_PREDICTION"):
            st.warning(f"ESP32 status: {safety_state} — {safety_reason}")
        st.caption("At boot, while disarmed, and before the first valid prediction, fan PWM is 0% (minimum/stop request) and heater PWM is 0%. A fault before any cooling tier starts keeps the fan idle because the heater has never been enabled; faults after thermal control starts request full fan. A prediction activates its cooling tier; heater PWM is held OFF until fresh fan tach pulses confirm rotation. Persistent sensor, fan, PWM or host communication faults request 100% fan and force the heater OFF. A missing/stale model prediction leaves the simulated heater OFF and fan idle until a fresh prediction arrives. Some 4-wire fans do not support a true zero-RPM stop, so confirm the physical fan response. The DS18B20 measures the prototype heatsink, not the NVIDIA GPU.")

    if link.connected and link.ready and link.sequence_synced and telem is None:
        st.warning("Firmware handshake succeeded, but live sensor/PWM telemetry is missing or older than 5 seconds. Hardware arming remains disabled.")

    st.session_state.safety_confirmed = st.checkbox(
        "I have checked the fan pinout, MOSFET/transistor wiring, fuses, heater mounting, independent thermal cutoff and emergency power disconnect.",
        value=st.session_state.safety_confirmed,
        disabled=not (link.connected and link.ready),
        help="Do not arm the physical heater until the purchased components and wiring have been checked against their datasheets.",
    )
    arm_col, disarm_col, arm_note = st.columns([1, 1, 2.6])
    can_arm = bool(
        link.connected and link.ready and link.sequence_synced and telem
        and telem.get("sensor_ok")
        and telem.get("pwm_init_ok") is True
        and not telem.get("requires_rearm", False)
        and telem.get("sensor_temp_c") is not None
        and float(telem.get("sensor_temp_c")) < S.RIG_SOFTWARE_CUTOFF_C
        and st.session_state.safety_confirmed
        and st.session_state.prepared_job is not None
        and st.session_state.running
    )
    if arm_col.button("Arm hardware", disabled=not can_arm, use_container_width=True, type="primary"):
        st.session_state.device_armed = True
        st.rerun()
    can_clear_recovered_fault = can_clear_recovered_fault_policy(
        telem,
        link_connected=link.connected,
        link_ready=link.ready,
        sequence_synced=link.sequence_synced,
        cutoff_c=S.RIG_SOFTWARE_CUTOFF_C,
    )
    disarm_label = "Clear recovered fault / disarm" if can_clear_recovered_fault else "Disarm outputs"
    disarm_enabled = bool(link.connected and link.ready and link.sequence_synced and (st.session_state.device_armed or can_clear_recovered_fault))
    if disarm_col.button(disarm_label, disabled=not disarm_enabled, use_container_width=True):
        disarm_device()
        st.rerun()
    arm_note.caption(
        "Arm requires live DS18B20 readings, a safe temperature and a prepared replay. The fan remains at 0% until the first prediction; fresh tach pulses are required before heater PWM is enabled. "
        "Clear recovered fault / disarm is available when the DS18B20 is healthy, below the cutoff, "
        "and PWM initialized; it forces heater OFF and does not certify the fan. Fresh tach pulses "
        "are still mandatory after re-arming, before heater output. An overtemperature or PWM-init "
        "lockout requires inspection and an ESP32 restart or repair."
    )


with st.container(border=True):
    device_panel()

# --------------------------- 2. CSV ---------------------------
with st.container(border=True):
    st.markdown('<div class="eco-step">02 · Workload input</div>', unsafe_allow_html=True)
    st.subheader("Upload one GPU job CSV")
    upload_col, interval_col = st.columns([2.5, 1])
    upload = upload_col.file_uploader(
        "NVIDIA-SMI / prepared GPU telemetry CSV",
        type=["csv", "xls"],
        help="CSV text is accepted even when named .csv.xls. A real Excel workbook is not accepted.",
    )
    fallback_interval = interval_col.number_input(
        "Fallback sample interval (s)",
        min_value=0.01, max_value=3600.0, value=1.0, step=0.1,
        help="Used only when no usable time or runtime column is present.",
    )

    if upload is not None:
        raw = upload.getvalue()
        digest = hashlib.sha256(raw).hexdigest()
        if digest != st.session_state.upload_hash:
            try:
                df_new = read_csv_bytes(raw)
                st.session_state.raw_df = df_new
                st.session_state.raw_name = upload.name
                st.session_state.auto_mapping = auto_map_columns(df_new.columns)
                st.session_state.upload_hash = digest
                st.session_state.prepared_job = None
                st.session_state.safety_confirmed = False
                for key in S.FEATURE_KEYS:
                    st.session_state.pop(f"map_{key}", None)
                reset_replay()
            except Exception as exc:
                st.session_state.raw_df = None
                st.session_state.prepared_job = None
                st.error(str(exc))

    if st.session_state.raw_df is not None:
        raw_df = st.session_state.raw_df
        auto = st.session_state.auto_mapping or {}
        summary = st.columns(3)
        summary[0].metric("Uploaded file", st.session_state.raw_name or "CSV")
        summary[1].metric("Source records", f"{len(raw_df):,}")
        summary[2].metric("Available columns", str(len(raw_df.columns)))
        with st.expander("Review the seven model input columns", expanded=False):
            st.caption("Check each selection. The seven features must refer to GPU telemetry, not CPU or system-RAM measurements.")
            mapping = {}
            for start in range(0, len(S.FEATURES), 2):
                pair = S.FEATURES[start:start + 2]
                cols = st.columns(2)
                for col, (key, label, unit) in zip(cols, pair):
                    guess = auto.get(key)
                    options = ["— not mapped —"] + list(raw_df.columns)
                    index = list(raw_df.columns).index(guess) + 1 if guess in raw_df.columns else 0
                    selected = col.selectbox(
                        f"{label} ({unit})",
                        options=options,
                        index=index,
                        key=f"map_{key}",
                    )
                    mapping[key] = None if selected == "— not mapped —" else selected

        # Reconstruct mapping from current widget state so the collapsed expander is safe.
        mapping = {}
        for key, _label, _unit in S.FEATURES:
            widget_value = st.session_state.get(f"map_{key}")
            if widget_value is None:
                widget_value = auto.get(key)
            mapping[key] = widget_value

        if st.button("Prepare one-second replay", type="primary", use_container_width=True):
            try:
                with st.spinner("Checking telemetry, preparing one-second rows and loading all nine XGBoost models…"):
                    prepared = prepare_job(raw_df, mapping, float(fallback_interval))
                    load_predictor()  # Preload before replay so the first 10 s inference cannot stall the serial command loop.
                st.session_state.prepared_job = prepared
                reset_replay()
                st.success(f"CSV validated. Heater command is limited to 0–{S.HEATER_MAX_PWM_PCT:.0f}% PWM (about 0–{S.HEATER_MAX_SAFE_POWER_W:.2f} W estimated).")
            except Exception as exc:
                st.session_state.prepared_job = None
                st.error(str(exc))
    else:
        st.info("Choose a CSV file to begin. The software can prepare data and run predictions without an ESP32 connected.")

# ------------------------- 3. Replay -------------------------
job = st.session_state.prepared_job
if job is not None:
    with st.container(border=True):
        st.markdown('<div class="eco-step">03 · Replay control</div>', unsafe_allow_html=True)
        st.subheader("One-second workload replay")
        supported = [w for w in S.WINDOWS_S if w <= job.duration_s]
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Replay rows", f"{len(job.rows):,}")
        m2.metric("Duration", f"{job.duration_s:,} s")
        m3.metric("GPU power range", f"{job.power_min_w:.1f}–{job.power_max_w:.1f} W")
        m4.metric("Available model stages", f"{len(supported)} / 9")
        st.caption(
            f"Time source: {job.time_source} · Source median interval: {job.source_interval_s:.3f} s · "
            f"Rows removed: {job.dropped_rows} · Empty seconds filled: {job.filled_seconds}."
        )
        if job.duration_s < min(S.WINDOWS_S):
            st.warning("This job is shorter than 10 seconds. The first 10-second model stage cannot be reached.")
        if job.filled_seconds:
            st.info("Some missing one-second bins were interpolated from adjacent telemetry readings.")

        replay_done = st.session_state.row_index >= len(job.rows)
        b1, b2, b3 = st.columns([1, 1, 1.25])
        if b1.button("Start / resume", type="primary", disabled=(st.session_state.running or replay_done), use_container_width=True):
            st.session_state.running = True
        if b2.button("Pause", disabled=not st.session_state.running, use_container_width=True):
            st.session_state.running = False
            disarm_device()
        if b3.button("Reset replay", use_container_width=True):
            reset_replay()
            st.rerun()
        st.caption(f"Heater power commands are sent every second and capped at {S.HEATER_MAX_PWM_PCT:.0f}% PWM (about {S.HEATER_MAX_SAFE_POWER_W:.2f} W estimated). Prediction uses exclusive staged model takeover: 10s runs at 10s and every 10s until 30s; then 30s takes over and 10s stops. At 60s, 60s takes over and 30s stops, continuing through 120/180/240/300/360/600s. Only the active model runs, using its own latest N one-second rows.")
else:
    st.info("After preparing the CSV, the replay controls and data summary will appear here.")


# ------------------------ 4. Live results ------------------------
@st.fragment(run_every=1.0)
def runtime_panel():
    current_job = st.session_state.prepared_job
    if st.session_state.running and current_job is not None:
        run_one_second()

    st.markdown('<div class="eco-step">04 · Live results</div>', unsafe_allow_html=True)
    st.subheader("Current GPU temperature vs XGBoost prediction")
    latest = st.session_state.latest_row
    telem_now = link.telemetry(max_age_s=S.SERIAL_STALE_S) if link.connected and link.ready else None
    record_telemetry_sample(telem_now)

    if latest:
        current_gpu = latest.get("current_gpu_temp_c")
        prediction = latest.get("predicted_peak_gpu_c")
        prediction_window = latest.get("prediction_window_s")
        prediction_mode = latest.get("prediction_mode", "waiting")
        input_start = latest.get("prediction_input_start_s")
        input_end = latest.get("prediction_input_end_s")
        delta = (float(prediction) - float(current_gpu)) if prediction is not None and current_gpu is not None else None
        a, b, c, d = st.columns(4)
        a.metric("Current GPU temperature · CSV", f"{float(current_gpu):.1f} °C" if current_gpu is not None else "—")
        no_prediction_label = "No fresh prediction" if prediction_mode == "prediction_stale_failsafe" else "Waiting for active model"
        b.metric("Predicted GPU peak", f"{float(prediction):.1f} °C" if prediction is not None else no_prediction_label)
        c.metric("Active XGBoost model", f"{int(prediction_window)} s model" if prediction_window else "Not ready")
        d.metric("Predicted peak − current", f"{delta:+.1f} °C" if delta is not None else "—")

        input_label = (
            f"{int(input_start)}–{int(input_end)} s ({int(prediction_window)} rows)"
            if input_start is not None and input_end is not None and prediction_window
            else "Waiting for first model window"
        )
        st.caption(f"Latest prediction input: {input_label}. One model is active at a time; each model takes over at its own threshold, then refreshes every {S.PREDICTION_INTERVAL_S} seconds using its own latest window.")
        if prediction_mode == "exclusive_rolling_window" and prediction is not None:
            age = latest.get("prediction_age_s") or 0
            eligible_stages = [w for w in S.WINDOWS_S if current_job and w <= current_job.duration_s]
            next_stage = next((w for w in eligible_stages if w > int(latest["elapsed_s"])), None)
            if next_stage is not None:
                stage_note = f"The {int(prediction_window)}s model is the only model running. The {next_stage}s model will take over in {next_stage - int(latest['elapsed_s'])} seconds."
            else:
                stage_note = f"The {int(prediction_window)}s model is the final and only active stage."
            st.info(
                f"Active model: {int(prediction_window)}s. Input rows: {input_label}. "
                f"Last prediction update: {age} seconds ago. {stage_note}"
            )
        elif prediction_mode == "prediction_stale_failsafe":
            st.error("The active model failed or its prediction became stale. No older, shorter-window prediction is reused; no fresh prediction is sent to the ESP32.")
        elif prediction is None:
            eligible_stages = [w for w in S.WINDOWS_S if current_job and w <= current_job.duration_s]
            next_window = next((w for w in eligible_stages if w > int(latest["elapsed_s"])), None)
            next_trigger = next_window if next_window is not None else min(S.WINDOWS_S)
            st.warning(f"Collecting telemetry until the next model threshold at {next_trigger} seconds. The ESP32 remains in its no-prediction safe state.")

        next_update = (S.PREDICTION_INTERVAL_S - (int(latest["elapsed_s"]) % S.PREDICTION_INTERVAL_S)) % S.PREDICTION_INTERVAL_S
        if next_update == 0:
            next_update = S.PREDICTION_INTERVAL_S
        e, f, g, h = st.columns(4)
        e.metric("Replay time", f"{latest['elapsed_s']:.0f} s")
        f.metric("GPU power from CSV", f"{latest['gpu_power_w']:.2f} W")
        g.metric("Next active-model update", f"{next_update} s" if current_job and st.session_state.running else ("Complete" if current_job and st.session_state.row_index >= len(current_job.rows) else f"{next_update} s"))
        h.metric("Heater PWM sent to ESP32", f"{latest.get('heater_pwm_sent_pct', 0.0):.1f}%")
        if current_job:
            progress = min(st.session_state.row_index, len(current_job.rows)) / len(current_job.rows)
            st.progress(progress)
            st.caption(f"Replay progress: {progress * 100:.1f}% · {min(st.session_state.row_index, len(current_job.rows)):,} / {len(current_job.rows):,} one-second records")

        hist_df = pd.DataFrame(st.session_state.replay_history)
        if not hist_df.empty and "current_gpu_temp_c" in hist_df:
            fig_compare = go.Figure()
            fig_compare.add_trace(go.Scatter(
                x=hist_df["elapsed_s"], y=hist_df["current_gpu_temp_c"],
                name="Current GPU temperature (CSV)", mode="lines",
                line=dict(color="#2563eb", width=2.5),
                hovertemplate="Time: %{x:.0f} s<br>Current GPU: %{y:.2f} °C<extra></extra>",
            ))
            pred_df = hist_df[
                hist_df.get("prediction_updated", pd.Series(False, index=hist_df.index)).astype(bool)
            ].dropna(subset=["predicted_peak_gpu_c"])
            if not pred_df.empty:
                custom = pred_df[["prediction_window_s", "prediction_input_start_s", "prediction_input_end_s"]].to_numpy()
                fig_compare.add_trace(go.Scatter(
                    x=pred_df["elapsed_s"], y=pred_df["predicted_peak_gpu_c"],
                    customdata=custom,
                    name="Active-model predicted GPU peak", mode="markers+lines",
                    line=dict(color="#0f766e", width=2, dash="dash"),
                    marker=dict(size=8, color="#0f766e", symbol="diamond"),
                    hovertemplate=(
                        "Prediction at: %{x:.0f} s<br>Predicted peak: %{y:.2f} °C<br>"
                        "Active model: %{customdata[0]} s<br>"
                        "Input rows: %{customdata[1]}–%{customdata[2]} s<extra></extra>"
                    ),
                ))
            fig_compare.update_layout(
                template="plotly_white", height=390,
                margin=dict(l=16, r=18, t=58, b=16),
                title=dict(text="GPU temperature: current measurement vs exclusive active-model prediction", font=dict(color="#172b3a", size=16)),
                paper_bgcolor="#ffffff", plot_bgcolor="#ffffff",
                font=dict(color="#30495a", size=12),
                legend=dict(orientation="h", y=1.12, x=0),
                xaxis=dict(title="Replay time (s)", gridcolor="#e7edf1"),
                yaxis=dict(title="GPU temperature (°C)", gridcolor="#e7edf1"),
                hovermode="x unified",
            )
            st.plotly_chart(fig_compare, use_container_width=True, config={"displayModeBar": False})
    else:
        st.info("Ready. Prepare and start a CSV replay to see current GPU temperature, model prediction and heater command.")

    st.markdown("#### Live values reported by the ESP32")
    if telem_now:
        # These are actual values received over the USB serial telemetry link.
        hw1, hw2, hw3, hw4 = st.columns(4)
        hw1.metric("Physical heatsink · DS18B20", f"{float(telem_now['sensor_temp_c']):.2f} °C" if telem_now.get("sensor_temp_c") is not None else "Sensor error")
        hw2.metric("Predicted peak received by ESP32", f"{float(telem_now['predicted_peak_gpu_c']):.1f} °C" if telem_now.get("predicted_peak_gpu_c") is not None else "Waiting for model")
        hw3.metric("Heater PWM command · GPIO18", f"{float(telem_now.get('heater_pwm_applied_pct', 0)):.1f}%")
        hw4.metric("Fan PWM command · blue wire", f"{float(telem_now['fan_pwm_applied_pct']):.1f}%" if telem_now.get("fan_pwm_applied_pct") is not None else "—")
        hw5, hw6, hw7, hw8 = st.columns(4)
        hw5.metric("Fan speed · tachometer", f"{float(telem_now['fan_rpm']):,.0f} RPM" if telem_now.get("fan_rpm") is not None else "Waiting for RPM")
        hw6.metric("ESP32-selected cooling tier", str(telem_now.get("tier", "—")))
        hw7.metric("Heater power · estimated", f"{float(telem_now.get('heater_power_est_w', 0)):.2f} W")
        hw8.metric("Hardware safety state", str(telem_now.get("safety_state", "—")))
        if telem_now.get("last_command_error"):
            st.warning(f"ESP32 command status: {telem_now.get('last_command_error')}")
        if telem_now.get("requires_rearm"):
            st.error("ESP32 safety lock is active. Outputs remain OFF until the fault is cleared and hardware is manually re-armed.")

        latest_seq = st.session_state.last_command_seq
        ack_seq = getattr(link, "last_ack_seq_seen", -1)
        if latest_seq is not None and ack_seq >= latest_seq:
            st.success(f"ESP32 communication confirmed: command #{latest_seq} acknowledged. Telemetry received over USB serial.")
        elif st.session_state.latest_row and st.session_state.latest_row.get("command_sent"):
            st.info(f"Latest command #{latest_seq} sent; waiting for its ESP32 acknowledgement. The board reports telemetry independently every 100 ms.")
        else:
            st.caption("ESP32 telemetry link is active. Command acknowledgement appears after the PC sends a replay command.")
        st.caption(f"ESP32 decision: {telem_now.get('reason', '—')}")

        with st.expander("Full ESP32 telemetry packet", expanded=False):
            returned = pd.DataFrame([
                {"Value": "Acknowledged command sequence", "Reading": telem_now.get("ack_seq"), "Unit": "sequence"},
                {"Value": "GPU power received from PC", "Reading": telem_now.get("gpu_power_w"), "Unit": "W"},
                {"Value": "Predicted GPU peak received from PC", "Reading": telem_now.get("predicted_peak_gpu_c"), "Unit": "°C"},
                {"Value": "Prediction model window received", "Reading": telem_now.get("prediction_window_s"), "Unit": "s"},
                {"Value": "Prediction mode received", "Reading": telem_now.get("prediction_mode", "not reported by older firmware"), "Unit": ""},
                {"Value": "Current physical temperature from DS18B20", "Reading": telem_now.get("sensor_temp_c"), "Unit": "°C"},
                {"Value": "DS18B20 retry/degraded state", "Reading": telem_now.get("sensor_degraded"), "Unit": ""},
                {"Value": "Consecutive invalid DS18B20 readings", "Reading": telem_now.get("sensor_invalid_streak"), "Unit": "samples"},
                {"Value": "Age of last valid temperature sample", "Reading": telem_now.get("sensor_sample_age_ms"), "Unit": "ms"},
                {"Value": "Age of last accepted PC command", "Reading": telem_now.get("host_command_age_ms"), "Unit": "ms"},
                {"Value": "ESP32-selected cooling tier", "Reading": telem_now.get("tier"), "Unit": ""},
                {"Value": "Heater PWM requested by PC", "Reading": telem_now.get("heater_pwm_requested_pct"), "Unit": "%"},
                {"Value": "Heater PWM output set by ESP32", "Reading": telem_now.get("heater_pwm_applied_pct"), "Unit": "%"},
                {"Value": "Heater power", "Reading": telem_now.get("heater_power_est_w"), "Unit": "W (estimated)"},
                {"Value": "Fan PWM output setting at fan control line", "Reading": telem_now.get("fan_pwm_applied_pct"), "Unit": "%"},
                {"Value": "ESP32 GPIO19 HIGH duty before transistor inversion", "Reading": telem_now.get("fan_gpio_high_pct"), "Unit": "%"},
                {"Value": "Fan tachometer speed", "Reading": telem_now.get("fan_rpm"), "Unit": "RPM"},
                {"Value": "Fan demand active", "Reading": telem_now.get("fan_demand_active"), "Unit": ""},
                {"Value": "Fan tachometer healthy", "Reading": telem_now.get("fan_ok"), "Unit": ""},
                {"Value": "Re-arm required", "Reading": telem_now.get("requires_rearm"), "Unit": ""},
                {"Value": "Hardware armed", "Reading": telem_now.get("armed"), "Unit": ""},
                {"Value": "Safety state", "Reading": telem_now.get("safety_state"), "Unit": ""},
                {"Value": "Safety explanation", "Reading": telem_now.get("reason"), "Unit": ""},
            ])
            st.dataframe(returned, use_container_width=True, hide_index=True)
        st.caption("The ESP32 emits telemetry every 100 ms; the DS18B20 hardware panel refreshes every 250 ms and the replay panel approximately once per second. PWM values are the duty-cycle settings reported by firmware, not oscilloscope measurements. Heater watts are estimated from PWM, nominal 12 V and 15 Ω; they are not directly measured because no power meter is installed.")

        telem_df = pd.DataFrame(st.session_state.telemetry_history)
        if not telem_df.empty:
            left, right = st.columns(2)
            with left:
                fig_temp = go.Figure()
                temp_df = telem_df.dropna(subset=["sensor_temp_c"])
                if not temp_df.empty:
                    fig_temp.add_trace(go.Scatter(
                        x=temp_df["elapsed_s"], y=temp_df["sensor_temp_c"],
                        name="Physical heatsink temperature", mode="lines",
                        line=dict(color="#d97706", width=2.4),
                    ))
                fig_temp.update_layout(
                    template="plotly_white", height=310,
                    title=dict(text="ESP32 physical sensor temperature", font=dict(color="#172b3a", size=15)),
                    paper_bgcolor="#ffffff", plot_bgcolor="#ffffff",
                    font=dict(color="#30495a", size=11),
                    margin=dict(l=12, r=12, t=52, b=12),
                    xaxis=dict(title="Seconds since ESP32 feedback began", gridcolor="#e7edf1"),
                    yaxis=dict(title="Heatsink temperature (°C)", gridcolor="#e7edf1"),
                )
                st.plotly_chart(fig_temp, use_container_width=True, config={"displayModeBar": False})
            with right:
                fig_act = go.Figure()
                fig_act.add_trace(go.Scatter(
                    x=telem_df["elapsed_s"], y=telem_df["heater_pwm_applied_pct"],
                    name="Heater PWM output set", mode="lines", line=dict(color="#d97706", width=2.2),
                ))
                fig_act.add_trace(go.Scatter(
                    x=telem_df["elapsed_s"], y=telem_df["fan_pwm_applied_pct"],
                    name="Fan PWM output set", mode="lines", line=dict(color="#0f766e", width=2.2),
                ))
                rpm_df = telem_df.dropna(subset=["fan_rpm"])
                if not rpm_df.empty:
                    fig_act.add_trace(go.Scatter(
                        x=rpm_df["elapsed_s"], y=rpm_df["fan_rpm"],
                        name="Fan RPM", mode="lines", yaxis="y2", line=dict(color="#2563eb", width=2),
                    ))
                fig_act.update_layout(
                    template="plotly_white", height=310,
                    title=dict(text="ESP32 actuator feedback", font=dict(color="#172b3a", size=15)),
                    paper_bgcolor="#ffffff", plot_bgcolor="#ffffff",
                    font=dict(color="#30495a", size=11),
                    margin=dict(l=12, r=45, t=52, b=12),
                    legend=dict(orientation="h", y=1.16, x=0),
                    xaxis=dict(title="Seconds since ESP32 feedback began", gridcolor="#e7edf1"),
                    yaxis=dict(title="PWM applied (%)", range=[0, 100], gridcolor="#e7edf1"),
                    yaxis2=dict(title="Fan RPM", overlaying="y", side="right", showgrid=False),
                )
                st.plotly_chart(fig_act, use_container_width=True, config={"displayModeBar": False})
    elif link.connected and link.ready:
        st.warning("Serial connection is open, but no fresh ESP32 telemetry has arrived in the last five seconds. The ESP32 command watchdog protects the heater and will request full fan speed if PC commands stop.")
    else:
        st.info("No ESP32 connected. CSV current-GPU-temperature and XGBoost prediction monitoring still work offline. Physical heatsink temperature, applied PWM and RPM appear here only after an ESP32 running protocol-v7 firmware is connected.")

    if st.session_state.last_error:
        st.error(st.session_state.last_error)

    if st.session_state.prediction_history:
        st.markdown("#### Active-model prediction history")
        pred_display = pd.DataFrame(st.session_state.prediction_history)[
            ["Model", "Prediction at", "Input data", "Predicted GPU peak", "inference_ms"]
        ].rename(columns={"inference_ms": "Inference time (ms)"})
        st.dataframe(pred_display.tail(25), use_container_width=True, hide_index=True)
        st.caption("Only the current stage model appears in each row. When a longer-window threshold is reached, the previous shorter model stops and the longer model takes over.")

    if current_job is not None and st.session_state.row_index >= len(current_job.rows):
        st.success("CSV replay complete. Model results are retained and physical outputs have been disarmed.")


with st.container(border=True):
    runtime_panel()

st.markdown(
    '<div class="eco-footnote">ECO-DC prototype · CSV telemetry → one-second aggregation → XGBoost prediction + scaled heater command → ESP32 cooling tier/fan control → ESP32 sensor, PWM, RPM and safety feedback. The DS18B20 measures the separate physical test rig, not the NVIDIA GPU.</div>',
    unsafe_allow_html=True,
)
