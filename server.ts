import path from 'node:path';
import { fileURLToPath } from 'node:url';
import express from 'express';
import { XGBoostEngine } from './src/lib/xgboostEngine.ts';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const PORT = Number(process.env.PORT) || 3000;
const HOST = '0.0.0.0';

const engine = new XGBoostEngine(path.join(__dirname, 'models'));

const app = express();
app.use(express.json({ limit: '15mb' }));

app.get('/api/health', (_req, res) => {
  res.json({ status: 'ok' });
});

app.post('/api/models/preload', (_req, res) => {
  try {
    const info = engine.loadAll();
    res.json({ ok: true, ...info });
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    res.status(500).json({ error: message });
  }
});

app.post('/api/predict', (req, res) => {
  try {
    const { window_s, rows } = req.body ?? {};
    if (typeof window_s !== 'number' || !Array.isArray(rows)) {
      res.status(400).json({ error: 'Request must include numeric window_s and rows array.' });
      return;
    }
    const result = engine.predict(rows, window_s);
    res.json(result);
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    res.status(400).json({ error: message });
  }
});

async function startServer() {
  if (process.env.NODE_ENV !== 'production') {
    const { createServer: createViteServer } = await import('vite');
    const vite = await createViteServer({
      server: { middlewareMode: true, hmr: false },
      appType: 'spa',
    });
    app.use(vite.middlewares);
  } else {
    const distDir = path.join(__dirname, 'dist');
    app.use(express.static(distDir));
    app.get('/{*splat}', (_req, res) => {
      res.sendFile(path.join(distDir, 'index.html'));
    });
  }

  app.listen(PORT, HOST, () => {
    console.log(`ECO-DC server running on http://${HOST}:${PORT}`);
  });
}

startServer().catch((err) => {
  console.error('Failed to start ECO-DC server:', err);
  process.exit(1);
});
