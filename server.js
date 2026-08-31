// server.js — WorldNewsMap v2 : multi-sources + article reader + translation
import express from 'express';
import { fileURLToPath } from 'url';
import { dirname, join } from 'path';
import { fetchGDELT } from './src/gdelt.js';
import { fetchAllRSS } from './src/rss.js';
import * as cache from './src/cache.js';

const __dirname = dirname(fileURLToPath(import.meta.url));
const app = express();
const PORT = process.env.PORT || 3000;

app.use(express.json());
app.use(express.static(join(__dirname, 'public')));

let seedN = 42;
function rnd() { seedN = (seedN * 1664525 + 1013904223) % 4294967296; return seedN / 4294967296; }

// ── /api/all ──
app.get('/api/all', (_req, res) => {
  const raw = cache.getAll();
  const articles = raw.map((a) => ({
    lat: a.lat, lng: a.lon, theme: a.theme, color: a.color,
    title: a.title, description: a.description || '', url: a.url,
    source: a.source, sourceCountry: a.feedCountry || '', zone: a.geoName || '',
    ts: a.ts ? Math.floor(a.ts / 1000) : 0,
    idx: Math.floor(rnd() * 1000),
    rot: +((rnd() - 0.5) * 26).toFixed(1),
    scl: +(0.86 + rnd() * 0.26).toFixed(3),
    dataSource: a.dataSource,
  }));
  res.setHeader('Cache-Control', 'public, max-age=120');
  res.json({ articles, count: articles.length,
    ts: lastRefreshTime ? new Date(lastRefreshTime).getTime() : 0,
    status: articles.length > 0 ? 'ok' : 'loading', lastRefresh: lastRefreshTime });
});

app.get('/api/ping', (_req, res) => {
  res.json({ ok: true, articles: cache.size(), status: cache.size() > 0 ? 'ok' : 'loading', lastRefresh: lastRefreshTime });
});

app.get('/api/stats', (_req, res) => {
  const articles = cache.getAll();
  const bySource = {}, byTheme = {};
  for (const a of articles) { bySource[a.dataSource] = (bySource[a.dataSource] || 0) + 1; byTheme[a.theme] = (byTheme[a.theme] || 0) + 1; }
  res.json({ total: articles.length, bySource, byTheme, lastRefresh: lastRefreshTime });
});

// ── /api/article — fetch + extract article text ──
app.get('/api/article', async (req, res) => {
  const { url } = req.query;
  if (!url) return res.status(400).json({ error: 'Missing url' });
  try {
    const r = await fetch(url, {
      signal: AbortSignal.timeout(12_000),
      headers: {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8',
        'Accept-Language': 'en-US,en;q=0.9,fr;q=0.8',
        'Cache-Control': 'no-cache',
        'Pragma': 'no-cache',
      },
      redirect: 'follow',
    });
    if (!r.ok) return res.json({ error: `HTTP ${r.status}` });
    const html = await r.text();
    const { paras, ogTitle, ogDesc } = extractText(html);
    res.setHeader('Cache-Control', 'public, max-age=600');
    res.json({ paragraphs: paras, text: paras.join('\n\n'), url: r.url, ogTitle, ogDesc });
  } catch (err) { res.json({ error: err.message || 'Fetch failed' }); }
});

function extractMeta(html, attr, val) {
  const rx1 = new RegExp(`<meta[^>]+${attr}="${val}"[^>]+content="([^"]+)"`, 'i');
  const rx2 = new RegExp(`<meta[^>]+content="([^"]+)"[^>]+${attr}="${val}"`, 'i');
  const m = html.match(rx1) || html.match(rx2);
  if (!m) return null;
  return m[1].replace(/&amp;/g,'&').replace(/&#39;/g,"'").replace(/&quot;/g,'"').replace(/&nbsp;/g,' ').trim();
}

function extractText(html) {
  // Extraire meta OG comme fallback
  const ogDesc  = extractMeta(html,'property','og:description') || extractMeta(html,'name','description');
  const ogTitle = extractMeta(html,'property','og:title');

  let c = html.replace(/<script[\s\S]*?<\/script>/gi, '').replace(/<style[\s\S]*?<\/style>/gi, '')
    .replace(/<nav[\s\S]*?<\/nav>/gi, '').replace(/<header[\s\S]*?<\/header>/gi, '')
    .replace(/<footer[\s\S]*?<\/footer>/gi, '').replace(/<aside[\s\S]*?<\/aside>/gi, '')
    .replace(/<figure[\s\S]*?<\/figure>/gi, '').replace(/<!--[\s\S]*?-->/g, '');

  // Sélecteurs étendus : article, main, + classes courantes de sites d'actu
  const art = c.match(/<article[\s\S]*?<\/article>/i)
    || c.match(/<main[\s\S]*?<\/main>/i)
    || c.match(/<div[^>]*class="[^"]*(?:article-body|article-content|article-text|story-body|story-content|news-body|post-body|post-content|entry-content|field-body|text-body|main-content|page-content|body-copy|content-body|articleBody)[^"]*"[\s\S]*?<\/div>/i)
    || c.match(/<section[^>]*class="[^"]*(?:article|story|content|post|news|body)[^"]*"[\s\S]*?<\/section>/i)
    || c.match(/<div[^>]*itemprop="articleBody"[\s\S]*?<\/div>/i);

  const src = art ? art[0] : c;
  const pRx = /<p[^>]*>([\s\S]*?)<\/p>/gi;
  const paras = []; let m;
  while ((m = pRx.exec(src)) !== null) {
    let t = m[1].replace(/<[^>]*>/g, '').replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>')
      .replace(/&#39;/g, "'").replace(/&quot;/g, '"').replace(/&nbsp;/g, ' ').replace(/\s+/g, ' ').trim();
    if (t.length > 30) paras.push(t);
  }
  if (paras.length >= 2) return { paras: paras.slice(0, 50), ogTitle, ogDesc };

  // Fallback texte brut du body
  const body = (c.match(/<body[\s\S]*?<\/body>/i) || [c])[0];
  const raw = body.replace(/<br\s*\/?>/gi, '\n').replace(/<\/(?:div|p|h[1-6]|li)>/gi, '\n').replace(/<[^>]*>/g, '')
    .replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&#39;/g, "'").replace(/&quot;/g, '"').replace(/&nbsp;/g, ' ');
  const lines = raw.split('\n').map(l => l.trim()).filter(l => l.length > 40).slice(0, 50);

  // Si toujours rien, renvoyer og:description comme contenu
  if (lines.length < 2 && ogDesc) return { paras: [ogDesc], ogTitle, ogDesc };
  return { paras: lines, ogTitle, ogDesc };
}

// ── /api/translate — MyMemory free API ──
app.post('/api/translate', async (req, res) => {
  const { text, to } = req.body;
  if (!text || !to) return res.status(400).json({ error: 'Missing text or to' });
  try {
    const chunks = splitText(text, 450);
    const out = [];
    for (const chunk of chunks) {
      const url = `https://api.mymemory.translated.net/get?q=${encodeURIComponent(chunk)}&langpair=autodetect|${to}`;
      const r = await fetch(url, { signal: AbortSignal.timeout(8_000) });
      const d = await r.json();
      out.push(d.responseStatus === 200 && d.responseData?.translatedText ? d.responseData.translatedText : chunk);
      if (chunks.length > 1) await new Promise(r => setTimeout(r, 300));
    }
    res.json({ translated: out.join('\n') });
  } catch (err) { res.json({ error: err.message || 'Translation failed' }); }
});

function splitText(text, max) {
  const sents = text.split(/(?<=[.!?])\s+/);
  const chunks = []; let cur = '';
  for (const s of sents) {
    if ((cur + ' ' + s).length > max && cur) { chunks.push(cur.trim()); cur = s; }
    else cur += (cur ? ' ' : '') + s;
  }
  if (cur.trim()) chunks.push(cur.trim());
  return chunks.length ? chunks : [text.slice(0, max)];
}

// ── Refresh pipeline ──
let lastRefreshTime = null;
async function refreshAll() {
  console.log('\n[Refresh] Loading...');
  const start = Date.now(); seedN = 42;
  const [rss, gdelt] = await Promise.allSettled([fetchAllRSS(), fetchGDELT()]);
  if (rss.status === 'fulfilled') { console.log(`  RSS: ${rss.value.length}`); cache.merge(rss.value); }
  else console.error('  RSS failed:', rss.reason?.message);
  if (gdelt.status === 'fulfilled') { console.log(`  GDELT: ${gdelt.value.length}`); cache.merge(gdelt.value); }
  else console.error('  GDELT failed:', gdelt.reason?.message);
  lastRefreshTime = new Date().toISOString();
  console.log(`[Refresh] ${cache.size()} total (${((Date.now() - start) / 1000).toFixed(1)}s)\n`);
}
refreshAll();
setInterval(refreshAll, 15 * 60 * 1000);
app.listen(PORT, () => console.log(`\n🌍 WorldNewsMap v2 on http://localhost:${PORT}\n`));
