import express from 'express';
import { fileURLToPath } from 'url';
import { dirname } from 'path';

const __dirname = dirname(fileURLToPath(import.meta.url));
const app = express();
const PORT = process.env.PORT || 3000;
const GNEWS_KEY = process.env.GNEWS_KEY || '';

if (!GNEWS_KEY) console.warn('⚠ GNEWS_KEY non définie — les requêtes API échoueront');

app.use(express.static(__dirname));

// Cache en mémoire (10 min)
const cache = new Map();
function cached(key, ttl, fn) {
  const c = cache.get(key);
  if (c && Date.now() - c.ts < ttl) return Promise.resolve(c.data);
  return fn().then(data => { cache.set(key, { data, ts: Date.now() }); return data; });
}

// GNews proxy
const GNEWS = 'https://gnews.io/api/v4';

app.get('/api/news', async (req, res) => {
  const { q, country, lang, max } = req.query;
  const query = q || 'news';
  const params = new URLSearchParams({
    q: query,
    lang: lang || 'en',
    max: Math.min(parseInt(max) || 10, 10).toString(),
    apikey: GNEWS_KEY,
  });
  if (country) params.set('country', country);

  const cacheKey = params.toString();
  try {
    const data = await cached(cacheKey, 10 * 60 * 1000, async () => {
      const r = await fetch(`${GNEWS}/search?${params}`, {
        headers: { 'User-Agent': 'WorldNewsMap/1.0' }
      });
      if (!r.ok) throw new Error(`GNews ${r.status}: ${await r.text()}`);
      return r.json();
    });
    res.setHeader('Cache-Control', 'public, max-age=600');
    res.json(data);
  } catch (err) {
    console.error('GNews error:', err.message);
    res.status(502).json({ error: 'GNews injoignable', detail: err.message });
  }
});

app.get('/api/headlines', async (req, res) => {
  const { country, lang, category, max } = req.query;
  const params = new URLSearchParams({
    lang: lang || 'en',
    max: Math.min(parseInt(max) || 10, 10).toString(),
    apikey: GNEWS_KEY,
  });
  if (country) params.set('country', country);
  if (category) params.set('category', category);

  const cacheKey = 'hl:' + params.toString();
  try {
    const data = await cached(cacheKey, 10 * 60 * 1000, async () => {
      const r = await fetch(`${GNEWS}/top-headlines?${params}`, {
        headers: { 'User-Agent': 'WorldNewsMap/1.0' }
      });
      if (!r.ok) throw new Error(`GNews ${r.status}: ${await r.text()}`);
      return r.json();
    });
    res.setHeader('Cache-Control', 'public, max-age=600');
    res.json(data);
  } catch (err) {
    console.error('GNews headlines error:', err.message);
    res.status(502).json({ error: 'GNews injoignable', detail: err.message });
  }
});

// Sanity check
app.get('/api/ping', (req, res) => {
  res.json({ ok: true, hasKey: !!GNEWS_KEY, keyPrefix: GNEWS_KEY.slice(0, 4) + '...' });
});

app.listen(PORT, () => console.log(`WorldNewsMap sur le port ${PORT} (clé GNews: ${GNEWS_KEY ? 'oui' : 'MANQUANTE'})`));
