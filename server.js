// server.js — WorldNewsMap v2 : multi-sources, géoloc par SUJET
// GDELT brut (géoloc native) + Google News RSS (géoloc NLP titre)
// Cache mémoire, rafraîchi toutes les 15 min

import express from 'express';
import { fileURLToPath } from 'url';
import { dirname, join } from 'path';
import { fetchGDELT } from './src/gdelt.js';
import { fetchAllRSS } from './src/rss.js';
import * as cache from './src/cache.js';

const __dirname = dirname(fileURLToPath(import.meta.url));
const app = express();
const PORT = process.env.PORT || 3000;

// ── Fichiers statiques (public/) ──
app.use(express.static(join(__dirname, 'public')));

// ── Seed pseudo-aléatoire reproductible pour rot/scl ──
let seedN = 42;
function rnd() { seedN = (seedN * 1664525 + 1013904223) % 4294967296; return seedN / 4294967296; }

// ── API : tous les articles ──
// Format compatible avec le frontend existant
app.get('/api/all', (_req, res) => {
  const raw = cache.getAll();

  // Transforme au format attendu par le frontend (lat/lng, idx, rot, scl...)
  const articles = raw.map((a, i) => ({
    lat:    a.lat,
    lng:    a.lon,
    theme:  a.theme,
    color:  a.color,
    title:  a.title,
    description: a.description || '',
    url:    a.url,
    source: a.source,
    sourceCountry: a.feedCountry || '',
    zone:   a.geoName || '',
    ts:     a.ts ? Math.floor(a.ts / 1000) : 0,
    idx:    Math.floor(rnd() * 1000),
    rot:    +((rnd() - 0.5) * 26).toFixed(1),
    scl:    +(0.86 + rnd() * 0.26).toFixed(3),
    dataSource: a.dataSource,
  }));

  res.setHeader('Cache-Control', 'public, max-age=120');
  res.json({
    articles,
    count: articles.length,
    ts: lastRefreshTime ? new Date(lastRefreshTime).getTime() : 0,
    status: articles.length > 0 ? 'ok' : 'loading',
    lastRefresh: lastRefreshTime,
  });
});

app.get('/api/ping', (_req, res) => {
  res.json({
    ok: true,
    articles: cache.size(),
    status: cache.size() > 0 ? 'ok' : 'loading',
    lastRefresh: lastRefreshTime,
  });
});

app.get('/api/stats', (_req, res) => {
  const articles = cache.getAll();
  const bySource = {};
  const byTheme = {};
  for (const a of articles) {
    bySource[a.dataSource] = (bySource[a.dataSource] || 0) + 1;
    byTheme[a.theme] = (byTheme[a.theme] || 0) + 1;
  }
  res.json({ total: articles.length, bySource, byTheme, lastRefresh: lastRefreshTime });
});

// ── Refresh pipeline ──
let lastRefreshTime = null;

async function refreshAll() {
  console.log('\n[Refresh] ⏳ Chargement multi-sources...');
  const start = Date.now();

  // Reset le seed pour que rot/scl soient stables entre les requêtes
  seedN = 42;

  const [rss, gdelt] = await Promise.allSettled([fetchAllRSS(), fetchGDELT()]);

  if (rss.status === 'fulfilled') {
    console.log(`  RSS: ${rss.value.length} articles géolocalisés par sujet`);
    cache.merge(rss.value);
  } else {
    console.error('  RSS échoué:', rss.reason?.message);
  }

  if (gdelt.status === 'fulfilled') {
    console.log(`  GDELT: ${gdelt.value.length} articles (géoloc native)`);
    cache.merge(gdelt.value);
  } else {
    console.error('  GDELT échoué:', gdelt.reason?.message);
  }

  lastRefreshTime = new Date().toISOString();
  const elapsed = ((Date.now() - start) / 1000).toFixed(1);
  console.log(`[Refresh] ✅ ${cache.size()} articles total (${elapsed}s)\n`);
}

// Charge au démarrage, puis toutes les 15 min
refreshAll();
setInterval(refreshAll, 15 * 60 * 1000);

// ── Démarrage ──
app.listen(PORT, () => {
  console.log(`\n🌍 WorldNewsMap v2 sur http://localhost:${PORT}\n`);
});
