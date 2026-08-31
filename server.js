import express from 'express';
import { fileURLToPath } from 'url';
import { dirname } from 'path';

const __dirname = dirname(fileURLToPath(import.meta.url));
const app = express();
const PORT = process.env.PORT || 3000;

app.use(express.static(__dirname));

async function fetchWithRetry(url, retries = 3) {
  for (let i = 0; i < retries; i++) {
    try {
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 8000);
      const res = await fetch(url, {
        headers: { 'User-Agent': 'WorldNewsMap/1.0' },
        signal: controller.signal,
      });
      clearTimeout(timeout);
      return res;
    } catch (err) {
      if (i === retries - 1) throw err;
      await new Promise(r => setTimeout(r, 600 * (i + 1)));
    }
  }
}

app.get('/api/gdelt', async (req, res) => {
  const { url } = req.query;
  if (!url || typeof url !== 'string')
    return res.status(400).json({ error: 'Paramètre url manquant' });

  let target;
  try { target = new URL(url); }
  catch { return res.status(400).json({ error: 'URL invalide' }); }

  if (target.hostname !== 'api.gdeltproject.org')
    return res.status(403).json({ error: 'Seul api.gdeltproject.org est autorisé' });

  try {
    const upstream = await fetchWithRetry(target.toString());
    if (!upstream.ok)
      return res.status(upstream.status).json({ error: `GDELT ${upstream.status}` });

    const body = await upstream.text();
    res.setHeader('Cache-Control', 'public, max-age=600');
    res.setHeader('Content-Type', 'application/json; charset=utf-8');
    res.setHeader('Access-Control-Allow-Origin', '*');
    return res.status(200).send(body);
  } catch (err) {
    console.error('GDELT fetch error:', err.message);
    return res.status(502).json({ error: 'GDELT injoignable', detail: String(err) });
  }
});

// Keepalive : ping GDELT toutes les 5 min pour eviter le cold start
setInterval(async () => {
  try {
    const controller = new AbortController();
    setTimeout(() => controller.abort(), 5000);
    await fetch('https://api.gdeltproject.org/api/v2/geo/geo?query=news&maxpoints=1&timespan=15&format=GeoJSON&mode=PointData', {
      signal: controller.signal,
      headers: { 'User-Agent': 'WorldNewsMap-keepalive/1.0' }
    });
    console.log('[keepalive] GDELT ok');
  } catch(e) { console.log('[keepalive] echec:', e.message); }
}, 5 * 60 * 1000);

app.listen(PORT, () => console.log(`WorldNewsMap sur le port ${PORT}`));
