import express from 'express';
import { fileURLToPath } from 'url';
import { dirname } from 'path';

const __dirname = dirname(fileURLToPath(import.meta.url));
const app = express();
const PORT = process.env.PORT || 3000;

app.use(express.static(__dirname));

app.get('/api/test', async (req, res) => {
  const tests = {};
  const t = async (name, url) => {
    try {
      const c = new AbortController();
      const to = setTimeout(() => c.abort(), 10000);
      const start = Date.now();
      const r = await fetch(url, { signal: c.signal, headers: { 'User-Agent': 'WorldNewsMap/1.0' } });
      clearTimeout(to);
      const body = await r.text();
      tests[name] = { ok: r.ok, status: r.status, ms: Date.now() - start, bytes: body.length, sample: body.slice(0, 200) };
    } catch (e) {
      tests[name] = { ok: false, error: e.message };
    }
  };

  // GDELT data files (hostname différent de l'API)
  await t('gdelt_data', 'https://data.gdeltproject.org/gdeltv2/lastupdate.txt');

  // GDELT GKG latest (fichier CSV brut, ~3MB)
  await t('gdelt_gkg_list', 'http://data.gdeltproject.org/gdeltv2/lastupdate-translation.txt');

  // Google News RSS
  await t('google_rss_us', 'https://news.google.com/rss?hl=en&gl=US&ceid=US:en');
  await t('google_rss_fr', 'https://news.google.com/rss?hl=fr&gl=FR&ceid=FR:fr');

  // Mediastack (gratuit, pas de clé pour le test)
  await t('newsdata', 'https://newsdata.io/api/1/latest?apikey=pub_test&language=en');

  res.json(tests);
});

app.get('/api/ping', (req, res) => res.json({ ok: true }));

app.listen(PORT, () => console.log(`Test server sur le port ${PORT}`));
