import express from 'express';
import { fileURLToPath } from 'url';
import { dirname } from 'path';

const __dirname = dirname(fileURLToPath(import.meta.url));
const app = express();
const PORT = process.env.PORT || 3000;

app.use(express.static(__dirname));

// ---- Pays avec coordonnées + paramètres Google News RSS ----
const FEEDS = [
  { cc:'us', hl:'en', gl:'US', lat:39.8, lng:-98.6, r:8 },
  { cc:'gb', hl:'en', gl:'GB', lat:52.4, lng:-1.5, r:2.5 },
  { cc:'fr', hl:'fr', gl:'FR', lat:46.6, lng:2.3, r:3 },
  { cc:'de', hl:'de', gl:'DE', lat:51.2, lng:10.4, r:2.8 },
  { cc:'it', hl:'it', gl:'IT', lat:42.5, lng:12.5, r:2.5 },
  { cc:'es', hl:'es', gl:'ES', lat:40.4, lng:-3.7, r:3 },
  { cc:'ru', hl:'ru', gl:'RU', lat:56, lng:50, r:12 },
  { cc:'ua', hl:'uk', gl:'UA', lat:49, lng:32, r:4 },
  { cc:'cn', hl:'zh-CN',gl:'CN',lat:35, lng:105, r:9 },
  { cc:'jp', hl:'ja', gl:'JP', lat:36, lng:138, r:3 },
  { cc:'in', hl:'en', gl:'IN', lat:22, lng:78, r:7 },
  { cc:'br', hl:'pt-BR',gl:'BR',lat:-14, lng:-52, r:9 },
  { cc:'au', hl:'en', gl:'AU', lat:-25, lng:134, r:7 },
  { cc:'ca', hl:'en', gl:'CA', lat:56, lng:-96, r:9 },
  { cc:'mx', hl:'es', gl:'MX', lat:23.6, lng:-102, r:5 },
  { cc:'za', hl:'en', gl:'ZA', lat:-29, lng:25, r:4 },
  { cc:'ng', hl:'en', gl:'NG', lat:9.1, lng:7.5, r:3 },
  { cc:'eg', hl:'ar', gl:'EG', lat:27, lng:30, r:3 },
  { cc:'il', hl:'he', gl:'IL', lat:31.5, lng:34.8, r:1 },
  { cc:'sa', hl:'ar', gl:'SA', lat:24, lng:45, r:4 },
  { cc:'tr', hl:'tr', gl:'TR', lat:39, lng:35, r:4 },
  { cc:'kr', hl:'ko', gl:'KR', lat:36, lng:128, r:1.5 },
  { cc:'id', hl:'id', gl:'ID', lat:-2, lng:118, r:6 },
  { cc:'ar', hl:'es', gl:'AR', lat:-34, lng:-64, r:6 },
  { cc:'pl', hl:'pl', gl:'PL', lat:52, lng:19.5, r:2.5 },
  { cc:'se', hl:'sv', gl:'SE', lat:62, lng:15, r:4 },
  { cc:'nl', hl:'nl', gl:'NL', lat:52.3, lng:5, r:1 },
  { cc:'pk', hl:'en', gl:'PK', lat:30, lng:70, r:4 },
  { cc:'ph', hl:'en', gl:'PH', lat:12.9, lng:121.8, r:3 },
  { cc:'th', hl:'th', gl:'TH', lat:15.9, lng:101, r:3 },
  { cc:'ke', hl:'en', gl:'KE', lat:-0.2, lng:37.9, r:3 },
  { cc:'co', hl:'es', gl:'CO', lat:4.6, lng:-74, r:3 },
];

const THEMES_COLORS = {
  conflit:'#ff1e3c', politique:'#2e7dff', economie:'#00d97e',
  climat:'#ffc400', societe:'#c74dff', sport:'#ff8a1e'
};

// Classification par mots-clés dans le titre (multilingue basique)
const THEME_RULES = [
  // Sport FIRST (very specific terms, low false positive)
  { theme:'sport',    rx:/\b(football|soccer|nba|nfl|nhl|mlb|tennis|olympic|champion|league|cup|tournament|f1|racing|athlete|sport|fifa|medal|coach|playoff|stadium|victoire|ballon|rugby|cricket|boxing|golf|swim|marathon|world cup|premier league|serie a|bundesliga|ligue 1|la liga|transfer|фут|спорт|матч|чемпіонат|deporte|fútbol|calcio)\b/i },

  // Conflit (guerre, terrorisme, violence armée) - specific military/war terms only
  { theme:'conflit',  rx:/\b(war |warzone|milit|attack|bomb|strike|troops|ceasefire|killed in|missile|shoot|combat|conflict|guerre|frappe|soldat|offensive|invasion|drone strike|weapon|terror|hostage|shelling|airstrike|casualties|frontline|battalion|artillery|ракет|війн|обстріл|атак|бомб|воєн)\b/i },

  // Economie
  { theme:'economie', rx:/\b(econom|market|stock|inflat|trade|gdp|bank|business|invest|profit|startup|crypto|bitcoin|employ|growth|recession|dollar|euro|bourse|PIB|financ|revenue|merger|acquisit|interest rate|fed |ecb |central bank|IPO|nasdaq|dow jones|s&p|економ|бізнес|economía|economia|Wirtschaft|marché|entreprise)\b/i },

  // Climat & environnement
  { theme:'climat',   rx:/\b(climat|weather|flood|storm|earthquake|wildfire|drought|hurricane|tornado|heatwave|carbon|emission|recycl|pollut|tsunami|volcano|tempête|inond|sécheresse|environm|renewable|solar|wind farm|glacier|arctic|sea level|deforest|biodiver|typhoon|cyclone|погод|клімат|medio ambiente)\b/i },

  // Société (culture, santé, éducation, justice, mouvements sociaux)
  { theme:'societe',  rx:/\b(protest|education|school|university|health|hospital|cultur|festival|museum|cinema|movie|film|music|concert|theater|theatre|art |artist|immig|refugee|housing|crime|justice|prison|drug|manif|éducation|santé|vaccinat|pandemic|abortion|lgbtq|racism|démograph|poverty|social|human right|women|child|community|церкв|освіт|cultura|cine|película|Bildung|Gesundheit|société|hôpital|spectacle)\b/i },

  // Politique = tout le reste (default, mais vérifié en dernier)
  { theme:'politique',rx:/./ },
];

function classifyTheme(title) {
  for (const r of THEME_RULES) {
    if (r.rx.test(title)) return r.theme;
  }
  return 'politique';
}

// Parse RSS XML simplement (pas besoin de librairie, RSS est très structuré)
function parseRSS(xml) {
  const items = [];
  const re = /<item>([\s\S]*?)<\/item>/g;
  let m;
  while ((m = re.exec(xml)) !== null) {
    const block = m[1];
    const tag = (t) => { const r = new RegExp(`<${t}[^>]*><!\\[CDATA\\[([\\s\\S]*?)\\]\\]><\\/${t}>|<${t}[^>]*>([\\s\\S]*?)<\\/${t}>`); const m2 = r.exec(block); return m2 ? (m2[1] || m2[2] || '').trim() : ''; };
    const title = tag('title').replace(/<[^>]*>/g, '').replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&#39;/g, "'").replace(/&quot;/g, '"');
    const link = tag('link');
    const pubDate = tag('pubDate');
    const source = tag('source');
    let rawDesc = tag('description');
    // Google News RSS descriptions contiennent du HTML complexe (listes, liens)
    // On extrait juste le texte lisible
    rawDesc = rawDesc.replace(/<a[^>]*>/gi, '').replace(/<\/a>/gi, '');
    rawDesc = rawDesc.replace(/<li[^>]*>/gi, ' • ').replace(/<\/li>/gi, '');
    rawDesc = rawDesc.replace(/<[^>]*>/g, '');
    rawDesc = rawDesc.replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>');
    rawDesc = rawDesc.replace(/&#39;/g, "'").replace(/&quot;/g, '"').replace(/&nbsp;/g, ' ');
    rawDesc = rawDesc.replace(/https?:\/\/\S+/g, '');  // retirer les URLs brutes
    rawDesc = rawDesc.replace(/\s+/g, ' ').trim();
    const desc = rawDesc.slice(0, 350);
    if (title && title.length > 10) {
      items.push({ title, url: link, date: pubDate, source: source || '', description: desc.slice(0, 400) });
    }
  }
  return items;
}

let seedN = 42;
function rnd() { seedN = (seedN * 1664525 + 1013904223) % 4294967296; return seedN / 4294967296; }

// ---- Cache global ----
let newsCache = { articles: [], ts: 0, count: 0, status: 'loading' };

async function fetchFeed(feed) {
  const url = `https://news.google.com/rss?hl=${feed.hl}&gl=${feed.gl}&ceid=${feed.gl}:${feed.hl}`;
  try {
    const r = await fetch(url, { headers: { 'User-Agent': 'WorldNewsMap/1.0' } });
    if (!r.ok) return [];
    const xml = await r.text();
    return parseRSS(xml);
  } catch (e) {
    console.warn(`RSS ${feed.cc} error:`, e.message);
    return [];
  }
}

async function refreshNews() {
  console.log('[refresh] Chargement Google News RSS pour', FEEDS.length, 'pays...');
  const allPins = [];
  let total = 0;

  // Toutes les requêtes en parallèle (RSS = pas de rate limit)
  const results = await Promise.all(FEEDS.map(async (feed) => {
    const articles = await fetchFeed(feed);
    return { feed, articles };
  }));

  for (const { feed, articles } of results) {
    total += articles.length;
    for (const a of articles) {
      const theme = classifyTheme(a.title);
      allPins.push({
        lat: +(feed.lat + (rnd() - 0.5) * feed.r * 1.4).toFixed(3),
        lng: +(feed.lng + (rnd() - 0.5) * feed.r * 1.4).toFixed(3),
        theme, color: THEMES_COLORS[theme],
        title: a.title, description: a.description || '', url: a.url,
        source: a.source, sourceCountry: feed.cc.toUpperCase(),
        ts: a.date ? Math.floor(new Date(a.date).getTime() / 1000) : 0,
        idx: Math.floor(rnd() * 1000),
        rot: +((rnd() - 0.5) * 26).toFixed(1),
        scl: +(0.86 + rnd() * 0.26).toFixed(3),
      });
    }
    console.log(`  ${feed.cc}: ${articles.length} articles`);
  }

  newsCache = { articles: allPins, ts: Date.now(), count: allPins.length, status: 'ok' };
  console.log(`[refresh] Total: ${allPins.length} punaises (${total} articles de ${FEEDS.length} pays)`);
}

app.get('/api/all', (req, res) => {
  res.setHeader('Cache-Control', 'public, max-age=120');
  res.json(newsCache);
});

app.get('/api/ping', (req, res) => {
  res.json({ ok: true, articles: newsCache.count, status: newsCache.status,
    lastRefresh: newsCache.ts ? new Date(newsCache.ts).toISOString() : null });
});

app.listen(PORT, async () => {
  console.log(`WorldNewsMap sur le port ${PORT}`);
  await refreshNews();
  // Rafraîchir toutes les 30 min (RSS = gratuit et illimité)
  setInterval(refreshNews, 30 * 60 * 1000);
});
