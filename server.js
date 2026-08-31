import express from 'express';
import { fileURLToPath } from 'url';
import { dirname } from 'path';

const __dirname = dirname(fileURLToPath(import.meta.url));
const app = express();
const PORT = process.env.PORT || 3000;
const GNEWS_KEY = process.env.GNEWS_KEY || '';

if (!GNEWS_KEY) console.warn('⚠ GNEWS_KEY manquante');

app.use(express.static(__dirname));

// ---- Cache global : articles pré-chargés ----
let newsCache = { articles: [], ts: 0 };

const CATS = [
  { theme: 'conflit',   cat: 'nation',   ccs: ['ua','il','ru','eg'] },
  { theme: 'politique', cat: 'nation',   ccs: ['us','gb','fr','de'] },
  { theme: 'economie',  cat: 'business', ccs: ['us','cn','de','jp'] },
  { theme: 'climat',    cat: 'science',  ccs: ['us','au','in','br'] },
  { theme: 'societe',   cat: 'general',  ccs: ['fr','br','ng','za'] },
  { theme: 'sport',     cat: 'sports',   ccs: ['gb','es','jp','us'] },
];

// Coordonnées des pays pour placer les punaises
const GEO = {
  us:{lat:39.8,lng:-98.6,r:8},gb:{lat:52.4,lng:-1.5,r:2.5},fr:{lat:46.6,lng:2.3,r:3},
  de:{lat:51.2,lng:10.4,r:2.8},it:{lat:42.5,lng:12.5,r:2.5},es:{lat:40.4,lng:-3.7,r:3},
  ru:{lat:56,lng:50,r:12},ua:{lat:49,lng:32,r:4},cn:{lat:35,lng:105,r:9},
  jp:{lat:36,lng:138,r:3},in:{lat:22,lng:78,r:7},br:{lat:-14,lng:-52,r:9},
  au:{lat:-25,lng:134,r:7},ca:{lat:56,lng:-96,r:9},mx:{lat:23.6,lng:-102,r:5},
  za:{lat:-29,lng:25,r:4},ng:{lat:9.1,lng:7.5,r:3},eg:{lat:27,lng:30,r:3},
  il:{lat:31.5,lng:34.8,r:1},sa:{lat:24,lng:45,r:4},tr:{lat:39,lng:35,r:4},
  pk:{lat:30,lng:70,r:4},kr:{lat:36,lng:128,r:1.5},id:{lat:-2,lng:118,r:6},
  ar:{lat:-34,lng:-64,r:6},co:{lat:4.6,lng:-74,r:3},pl:{lat:52,lng:19.5,r:2.5},
  nl:{lat:52.3,lng:5,r:1},se:{lat:62,lng:15,r:4},ph:{lat:12.9,lng:121.8,r:3},
};

const THEMES_COLORS = {
  conflit:'#ff1e3c',politique:'#2e7dff',economie:'#00d97e',
  climat:'#ffc400',societe:'#c74dff',sport:'#ff8a1e',
};

let seedN = 42;
function rnd() { seedN = (seedN * 1664525 + 1013904223) % 4294967296; return seedN / 4294967296; }

async function fetchGNews(cat, country) {
  const params = new URLSearchParams({ category: cat, lang: 'en', max: '10', apikey: GNEWS_KEY });
  if (country) params.set('country', country);
  try {
    const r = await fetch(`https://gnews.io/api/v4/top-headlines?${params}`, {
      headers: { 'User-Agent': 'WorldNewsMap/1.0' }
    });
    if (!r.ok) { console.warn(`GNews ${r.status} pour ${cat}/${country||'world'}`); return []; }
    const j = await r.json();
    return j.articles || [];
  } catch (e) { console.warn('GNews fetch error:', e.message); return []; }
}

function sleep(ms) { return new Promise(r => setTimeout(r, ms)); }

async function refreshNews() {
  console.log('[refresh] Chargement des articles GNews...');
  const pins = [];

  for (const c of CATS) {
    // Une requête par catégorie, avec un pays aléatoire pour varier
    const cc = c.ccs[Math.floor(rnd() * c.ccs.length)];
    const articles = await fetchGNews(c.cat, cc);
    console.log(`  ${c.theme}/${cc}: ${articles.length} articles`);

    for (const a of articles) {
      const geo = GEO[cc] || { lat: 0, lng: 0, r: 5 };
      pins.push({
        lat: +(geo.lat + (rnd() - 0.5) * geo.r * 1.4).toFixed(3),
        lng: +(geo.lng + (rnd() - 0.5) * geo.r * 1.4).toFixed(3),
        theme: c.theme, color: THEMES_COLORS[c.theme],
        title: a.title || '', description: a.description || '',
        url: a.url || '', image: a.image || '',
        source: a.source?.name || '', sourceCountry: cc.toUpperCase(),
        ts: a.publishedAt ? Math.floor(new Date(a.publishedAt).getTime() / 1000) : 0,
        idx: Math.floor(rnd() * 1000),
        rot: +((rnd() - 0.5) * 26).toFixed(1),
        scl: +(0.86 + rnd() * 0.26).toFixed(3),
      });
    }

    await sleep(1400); // respecter le rate limit GNews (1 req/sec)
  }

  // Deuxième passe : requêtes mondiales (sans filtre pays) pour plus de diversité
  for (const c of CATS) {
    const articles = await fetchGNews(c.cat, null);
    console.log(`  ${c.theme}/world: ${articles.length} articles`);

    for (const a of articles) {
      // Répartir sur les pays du thème
      const cc = c.ccs[Math.floor(rnd() * c.ccs.length)];
      const geo = GEO[cc] || { lat: 0, lng: 0, r: 5 };
      pins.push({
        lat: +(geo.lat + (rnd() - 0.5) * geo.r * 1.4).toFixed(3),
        lng: +(geo.lng + (rnd() - 0.5) * geo.r * 1.4).toFixed(3),
        theme: c.theme, color: THEMES_COLORS[c.theme],
        title: a.title || '', description: a.description || '',
        url: a.url || '', image: a.image || '',
        source: a.source?.name || '', sourceCountry: cc.toUpperCase(),
        ts: a.publishedAt ? Math.floor(new Date(a.publishedAt).getTime() / 1000) : 0,
        idx: Math.floor(rnd() * 1000),
        rot: +((rnd() - 0.5) * 26).toFixed(1),
        scl: +(0.86 + rnd() * 0.26).toFixed(3),
      });
    }

    await sleep(1400);
  }

  newsCache = { articles: pins, ts: Date.now(), count: pins.length };
  console.log(`[refresh] ${pins.length} punaises chargées (${CATS.length * 2} requêtes API utilisées)`);
}

// Endpoint unique : le client récupère tout d'un coup
app.get('/api/all', (req, res) => {
  res.setHeader('Cache-Control', 'public, max-age=300');
  res.json(newsCache);
});

app.get('/api/ping', (req, res) => {
  res.json({ ok: true, hasKey: !!GNEWS_KEY, articles: newsCache.count || 0, lastRefresh: newsCache.ts ? new Date(newsCache.ts).toISOString() : null });
});

app.listen(PORT, async () => {
  console.log(`WorldNewsMap sur le port ${PORT}`);
  await refreshNews();
  // Rafraîchir toutes les 2h (12 requêtes × 12 = 144/jour, sous la limite de 100... on fait toutes les 3h pour être safe)
  setInterval(refreshNews, 3 * 60 * 60 * 1000);
});
