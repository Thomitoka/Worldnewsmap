import express from 'express';
import { fileURLToPath } from 'url';
import { dirname } from 'path';

const __dirname = dirname(fileURLToPath(import.meta.url));
const app = express();
const PORT = process.env.PORT || 3000;

app.use(express.static(__dirname));

// Route de diagnostic : teste si Render peut joindre GDELT
app.get('/api/test', async (req, res) => {
  const tests = {};

  // Test 1 : DNS résolution
  try {
    const dns = await import('dns');
    const addr = await dns.promises.resolve4('api.gdeltproject.org');
    tests.dns = { ok: true, ip: addr };
  } catch (e) {
    tests.dns = { ok: false, error: e.message };
  }

  // Test 2 : fetch GDELT avec une requête minuscule
  const testUrl = 'https://api.gdeltproject.org/api/v2/geo/geo?query=news&maxpoints=1&timespan=15&format=GeoJSON&mode=PointData';
  try {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 15000);
    const start = Date.now();
    const r = await fetch(testUrl, {
      signal: controller.signal,
      headers: { 'User-Agent': 'WorldNewsMap-test/1.0' }
    });
    clearTimeout(timeout);
    const ms = Date.now() - start;
    const body = await r.text();
    tests.gdelt = { ok: r.ok, status: r.status, ms, bodyLength: body.length, sample: body.slice(0, 300) };
  } catch (e) {
    tests.gdelt = { ok: false, error: e.message, cause: e.cause ? String(e.cause) : null };
  }

  // Test 3 : fetch un site connu (pour vérifier que le réseau sort)
  try {
    const r2 = await fetch('https://httpbin.org/get', { headers: { 'User-Agent': 'test' } });
    tests.httpbin = { ok: r2.ok, status: r2.status };
  } catch (e) {
    tests.httpbin = { ok: false, error: e.message };
  }

  res.json(tests);
});

// Relais GDELT
app.get('/api/gdelt', async (req, res) => {
  const { url } = req.query;
  if (!url) return res.status(400).json({ error: 'url manquant' });

  let target;
  try { target = new URL(url); }
  catch { return res.status(400).json({ error: 'URL invalide' }); }

  if (target.hostname !== 'api.gdeltproject.org')
    return res.status(403).json({ error: 'Seul api.gdeltproject.org est autorisé' });

  try {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 15000);
    const upstream = await fetch(target.toString(), {
      signal: controller.signal,
      headers: { 'User-Agent': 'WorldNewsMap/1.0' }
    });
    clearTimeout(timeout);
    if (!upstream.ok)
      return res.status(upstream.status).json({ error: `GDELT ${upstream.status}` });

    const body = await upstream.text();
    res.setHeader('Cache-Control', 'public, max-age=600');
    res.setHeader('Content-Type', 'application/json; charset=utf-8');
    res.setHeader('Access-Control-Allow-Origin', '*');
    return res.status(200).send(body);
  } catch (err) {
    console.error('GDELT fetch error:', err.message, err.cause);
    return res.status(502).json({ error: 'GDELT injoignable', detail: err.message, cause: err.cause ? String(err.cause) : null });
  }
});

app.listen(PORT, () => console.log(`WorldNewsMap sur le port ${PORT}`));
