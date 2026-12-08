import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';

export interface ReplayHistoryPoint {
  elapsed_s: number;
  gpu_power_w: number;
  current_gpu_temp_c: number;
  heater_pwm_pct: number;
  heater_pwm_sent_pct: number;
  heater_target_w: number;
  predicted_peak_gpu_c: number | null;
  prediction_window_s: number | null;
  prediction_model: string | null;
  prediction_input_start_s: number | null;
  prediction_input_end_s: number | null;
  prediction_mode: string;
  prediction_age_s: number | null;
  prediction_updated: boolean;
  active_model_due: boolean;
  command_sent: boolean;
  command_seq: number | null;
  telemetry_degraded: boolean;
  sensor_degraded: boolean;
}

export interface TelemetryHistoryPoint {
  elapsed_s: number;
  sensor_temp_c: number | null;
  fan_pwm_applied_pct: number | null;
  heater_pwm_applied_pct: number | null;
  heater_power_est_w: number | null;
  fan_rpm: number | null;
  tier: string | null;
  safety_state: string | null;
}

function DiamondDot(props: { cx?: number; cy?: number; value?: number | null }) {
  const { cx, cy, value } = props;
  if (cx === undefined || cy === undefined || value === null || value === undefined) {
    return null;
  }
  const r = 5;
  const points = `${cx},${cy - r} ${cx + r},${cy} ${cx},${cy + r} ${cx - r},${cy}`;
  return <polygon points={points} fill="#0f766e" stroke="#ffffff" strokeWidth={1} />;
}

export function GpuComparisonChart({
  history,
}: {
  history: ReplayHistoryPoint[];
}) {
  const chartData = history.map((row) => ({
    elapsed_s: row.elapsed_s,
    current_gpu_temp_c: row.current_gpu_temp_c,
    predicted_point:
      row.prediction_updated && row.predicted_peak_gpu_c !== null
        ? row.predicted_peak_gpu_c
        : null,
    prediction_window_s: row.prediction_window_s,
    prediction_input_start_s: row.prediction_input_start_s,
    prediction_input_end_s: row.prediction_input_end_s,
  }));

  return (
    <div className="bg-white border border-[#d8e2e9] rounded-[12px] p-4 mt-4">
      <div className="text-[#172b3a] font-bold text-[15px] mb-2">
        GPU temperature: current measurement vs exclusive active-model prediction
      </div>
      <div className="w-full h-[360px]">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart
            data={chartData}
            margin={{ top: 14, right: 20, left: 10, bottom: 20 }}
          >
            <CartesianGrid stroke="#e7edf1" strokeDasharray="3 3" />
            <XAxis
              dataKey="elapsed_s"
              type="number"
              domain={['dataMin', 'dataMax']}
              tick={{ fill: '#30495a', fontSize: 12 }}
              label={{
                value: 'Replay time (s)',
                position: 'insideBottom',
                offset: -10,
                fill: '#30495a',
                fontSize: 12,
              }}
            />
            <YAxis
              tick={{ fill: '#30495a', fontSize: 12 }}
              label={{
                value: 'GPU temperature (°C)',
                angle: -90,
                position: 'insideLeft',
                fill: '#30495a',
                fontSize: 12,
              }}
            />
            <Tooltip
              content={({ active, payload, label }) => {
                if (!active || !payload || payload.length === 0) return null;
                const pt = payload[0]?.payload as (typeof chartData)[number];
                return (
                  <div className="bg-white border border-[#d8e2e9] rounded-lg px-3 py-2 shadow-md text-xs text-[#172b3a]">
                    <div className="font-semibold mb-1">Time: {Number(label).toFixed(0)} s</div>
                    <div className="text-[#2563eb]">
                      Current GPU: {pt.current_gpu_temp_c.toFixed(2)} °C
                    </div>
                    {pt.predicted_point !== null && (
                      <div className="text-[#0f766e] mt-1">
                        <div>Predicted peak: {pt.predicted_point.toFixed(2)} °C</div>
                        <div>Active model: {pt.prediction_window_s} s</div>
                        <div>
                          Input rows: {pt.prediction_input_start_s}–{pt.prediction_input_end_s} s
                        </div>
                      </div>
                    )}
                  </div>
                );
              }}
            />
            <Legend verticalAlign="top" align="left" wrapperStyle={{ paddingBottom: 10 }} />
            <Line
              type="monotone"
              dataKey="current_gpu_temp_c"
              name="Current GPU temperature (CSV)"
              stroke="#2563eb"
              strokeWidth={2.5}
              dot={false}
              isAnimationActive={false}
            />
            <Line
              type="monotone"
              dataKey="predicted_point"
              name="Active-model predicted GPU peak"
              stroke="#0f766e"
              strokeWidth={2}
              strokeDasharray="6 4"
              connectNulls
              dot={<DiamondDot />}
              activeDot={{ r: 6, fill: '#0f766e' }}
              isAnimationActive={false}
            />
          </LineChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

export function Esp32TelemetryCharts({
  history,
}: {
  history: TelemetryHistoryPoint[];
}) {
  if (history.length === 0) return null;

  return (
    <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 mt-4">
      <div className="bg-white border border-[#d8e2e9] rounded-[12px] p-4">
        <div className="text-[#172b3a] font-bold text-[15px] mb-2">
          ESP32 physical sensor temperature
        </div>
        <div className="w-full h-[280px]">
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={history} margin={{ top: 10, right: 16, left: 6, bottom: 20 }}>
              <CartesianGrid stroke="#e7edf1" strokeDasharray="3 3" />
              <XAxis
                dataKey="elapsed_s"
                type="number"
                tick={{ fill: '#30495a', fontSize: 11 }}
                label={{
                  value: 'Seconds since ESP32 feedback began',
                  position: 'insideBottom',
                  offset: -10,
                  fill: '#30495a',
                  fontSize: 11,
                }}
              />
              <YAxis
                tick={{ fill: '#30495a', fontSize: 11 }}
                label={{
                  value: 'Heatsink temperature (°C)',
                  angle: -90,
                  position: 'insideLeft',
                  fill: '#30495a',
                  fontSize: 11,
                }}
              />
              <Tooltip />
              <Line
                type="monotone"
                dataKey="sensor_temp_c"
                name="Physical heatsink temperature"
                stroke="#d97706"
                strokeWidth={2.4}
                dot={false}
                connectNulls
                isAnimationActive={false}
              />
            </LineChart>
          </ResponsiveContainer>
        </div>
      </div>

      <div className="bg-white border border-[#d8e2e9] rounded-[12px] p-4">
        <div className="text-[#172b3a] font-bold text-[15px] mb-2">
          ESP32 actuator feedback
        </div>
        <div className="w-full h-[280px]">
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={history} margin={{ top: 10, right: 16, left: 6, bottom: 20 }}>
              <CartesianGrid stroke="#e7edf1" strokeDasharray="3 3" />
              <XAxis
                dataKey="elapsed_s"
                type="number"
                tick={{ fill: '#30495a', fontSize: 11 }}
                label={{
                  value: 'Seconds since ESP32 feedback began',
                  position: 'insideBottom',
                  offset: -10,
                  fill: '#30495a',
                  fontSize: 11,
                }}
              />
              <YAxis
                yAxisId="left"
                domain={[0, 100]}
                tick={{ fill: '#30495a', fontSize: 11 }}
                label={{
                  value: 'PWM applied (%)',
                  angle: -90,
                  position: 'insideLeft',
                  fill: '#30495a',
                  fontSize: 11,
                }}
              />
              <YAxis
                yAxisId="right"
                orientation="right"
                tick={{ fill: '#30495a', fontSize: 11 }}
                label={{
                  value: 'Fan RPM',
                  angle: 90,
                  position: 'insideRight',
                  fill: '#30495a',
                  fontSize: 11,
                }}
              />
              <Tooltip />
              <Legend verticalAlign="top" align="left" wrapperStyle={{ fontSize: 11 }} />
              <Line
                yAxisId="left"
                type="monotone"
                dataKey="heater_pwm_applied_pct"
                name="Heater PWM output set"
                stroke="#d97706"
                strokeWidth={2.2}
                dot={false}
                connectNulls
                isAnimationActive={false}
              />
              <Line
                yAxisId="left"
                type="monotone"
                dataKey="fan_pwm_applied_pct"
                name="Fan PWM output set"
                stroke="#0f766e"
                strokeWidth={2.2}
                dot={false}
                connectNulls
                isAnimationActive={false}
              />
              <Line
                yAxisId="right"
                type="monotone"
                dataKey="fan_rpm"
                name="Fan RPM"
                stroke="#2563eb"
                strokeWidth={2}
                dot={false}
                connectNulls
                isAnimationActive={false}
              />
            </LineChart>
          </ResponsiveContainer>
        </div>
      </div>
    </div>
  );
}
