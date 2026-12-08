# ECO-DC · GPU Thermal Control

Web dashboard for uploading NVIDIA GPU telemetry CSVs, replaying workloads at 1 Hz, running staged peak GPU temperature predictions across the nine trained XGBoost models (`10s` through `600s`), and interfacing with an ECO-DC protocol-v7 ESP32 controller via Web Serial.

## Stack
- **Frontend**: React 19, TypeScript, Vite, Tailwind CSS, Recharts
- **Backend**: Node.js 22, Express (`server.ts`), pure TypeScript XGBoost JSON `gbtree` inference engine loading the supplied models in `models/`

## Running Locally
```bash
npm install
npm run dev
```
The server listens on `0.0.0.0:3000`.
