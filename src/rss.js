// src/rss.js — Google News RSS (32 pays, gratuit, illimité)
// Géolocalise par SUJET quand possible, sinon fallback pays source

import { extractGeo } from './geoExtract.js';

const FEEDS = [
  { code:'US', lang:'en',  gl:'US', lat:39.8, lng:-98.6, r:8 },
  { code:'GB', lang:'en',  gl:'GB', lat:52.4, lng:-1.5, r:2.5 },
  { code:'CA', lang:'en',  gl:'CA', lat:56, lng:-96, r:9 },
  { code:'AU', lang:'en',  gl:'AU', lat:-25, lng:134, r:7 },
  { code:'IN', lang:'en',  gl:'IN', lat:22, lng:78, r:7 },
  { code:'FR', lang:'fr',  gl:'FR', lat:46.6, lng:2.3, r:3 },
  { code:'DE', lang:'de',  gl:'DE', lat:51.2, lng:10.4, r:2.8 },
  { code:'IT', lang:'it',  gl:'IT', lat:42.5, lng:12.5, r:2.5 },
  { code:'ES', lang:'es',  gl:'ES', lat:40.4, lng:-3.7, r:3 },
  { code:'BR', lang:'pt-BR',gl:'BR',lat:-14, lng:-52, r:9 },
  { code:'MX', lang:'es',  gl:'MX', lat:23.6, lng:-102, r:5 },
  { code:'AR', lang:'es',  gl:'AR', lat:-34, lng:-64, r:6 },
  { code:'JP', lang:'ja',  gl:'JP', lat:36, lng:138, r:3 },
  { code:'KR', lang:'ko',  gl:'KR', lat:36, lng:128, r:1.5 },
  { code:'CN', lang:'zh-CN',gl:'CN',lat:35, lng:105, r:9 },
  { code:'RU', lang:'ru',  gl:'RU', lat:56, lng:50, r:12 },
  { code:'TR', lang:'tr',  gl:'TR', lat:39, lng:35, r:4 },
  { code:'PL', lang:'pl',  gl:'PL', lat:52, lng:19.5, r:2.5 },
  { code:'NL', lang:'nl',  gl:'NL', lat:52.3, lng:5, r:1 },
  { code:'SE', lang:'sv',  gl:'SE', lat:62, lng:15, r:4 },
  { code:'NG', lang:'en',  gl:'NG', lat:9.1, lng:7.5, r:3 },
  { code:'ZA', lang:'en',  gl:'ZA', lat:-29, lng:25, r:4 },
  { code:'EG', lang:'ar',  gl:'EG', lat:27, lng:30, r:3 },
  { code:'SA', lang:'ar',  gl:'SA', lat:24, lng:45, r:4 },
  { code:'IL', lang:'he',  gl:'IL', lat:31.5, lng:34.8, r:1 },
  { code:'PK', lang:'en',  gl:'PK', lat:30, lng:70, r:4 },
  { code:'ID', lang:'id',  gl:'ID', lat:-2, lng:118, r:6 },
  { code:'TH', lang:'th',  gl:'TH', lat:15.9, lng:101, r:3 },
  { code:'PH', lang:'en',  gl:'PH', lat:12.9, lng:121.8, r:3 },
  { code:'UA', lang:'uk',  gl:'UA', lat:49, lng:32, r:4 },
  { code:'CO', lang:'es',  gl:'CO', lat:4.6, lng:-74, r:3 },
  { code:'KE', lang:'en',  gl:'KE', lat:-0.2, lng:37.9, r:3 },
];

// Thèmes identiques au frontend (français)
const THEME_COLORS = {
  conflit:   '#ff1e3c',
  politique: '#2e7dff',
  economie:  '#00d97e',
  climat:    '#ffc400',
  societe:   '#c74dff',
  sport:     '#ff8a1e',
};

// Classification par mots-clés (multilingue)
const THEME_RULES = [
  { theme:'sport',    rx:/\b(football|soccer|nba|nfl|nhl|mlb|tennis|olympic|champion|league|cup|tournament|f1|racing|athlete|sport|fifa|medal|coach|playoff|stadium|victoire|ballon|rugby|cricket|boxing|golf|swim|marathon|world cup|premier league|serie a|bundesliga|ligue 1|la liga|transfer|deporte|fútbol|calcio)\b/i },
  { theme:'conflit',  rx:/\b(war |warzone|milit|attack|bomb|strike|troops|ceasefire|killed in|missile|shoot|combat|conflict|guerre|frappe|soldat|offensive|invasion|drone strike|weapon|terror|hostage|shelling|airstrike|casualties|frontline|battalion|artillery)\b/i },
  { theme:'economie', rx:/\b(econom|market|stock|inflat|trade|gdp|bank|business|invest|profit|startup|crypto|bitcoin|employ|growth|recession|dollar|euro|bourse|PIB|financ|revenue|merger|acquisit|interest rate|fed |ecb |central bank|IPO|nasdaq|dow jones|s&p|economía|economia|Wirtschaft|marché|entreprise)\b/i },
  { theme:'climat',   rx:/\b(climat|weather|flood|storm|earthquake|wildfire|drought|hurricane|tornado|heatwave|carbon|emission|recycl|pollut|tsunami|volcano|tempête|inond|sécheresse|environm|renewable|solar|wind farm|glacier|arctic|sea level|deforest|biodiver|typhoon|cyclone|medio ambiente)\b/i },
  { theme:'societe',  rx:/\b(protest|education|school|university|health|hospital|cultur|festival|museum|cinema|movie|film|music|concert|theater|theatre|art |artist|immig|refugee|housing|crime|justice|prison|drug|manif|éducation|santé|vaccinat|pandemic|abortion|racism|poverty|social|human right|women|child|community|cultura|cine|película|Bildung|Gesundheit|société|hôpital|spectacle)\b/i },
  { theme:'politique',rx:/./ },
];

function classifyTheme(title) {
  for (const r of THEME_RULES) {
    if (r.rx.test(title)) return r.theme;
  }
  return 'politique';
}

// Pseudo-random reproductible
let seed = 777;
function rnd() { seed = (seed * 1664525 + 1013904223) % 4294967296; return seed / 4294967296; }

function parseItem(xml) {
  const get = (tag) => {
    const m = xml.match(new RegExp(`<${tag}[^>]*>([\\s\\S]*?)</${tag}>`));
    return m ? m[1].replace(/<!\[CDATA\[([\s\S]*?)\]\]>/g, '$1').trim() : '';
  };
  let desc = get('description');
  desc = desc.replace(/<a[^>]*>/gi, '').replace(/<\/a>/gi, '');
  desc = desc.replace(/<li[^>]*>/gi, ' • ').replace(/<\/li>/gi, '');
  desc = desc.replace(/<[^>]*>/g, '');
  desc = desc.replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>');
  desc = desc.replace(/&#39;/g, "'").replace(/&quot;/g, '"').replace(/&nbsp;/g, ' ');
  desc = desc.replace(/https?:\/\/\S+/g, '').replace(/\s+/g, ' ').trim();

  let title = get('title');
  title = title.replace(/<[^>]*>/g, '').replace(/&amp;/g, '&').replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>').replace(/&#39;/g, "'").replace(/&quot;/g, '"');

  return {
    title,
    link:    get('link'),
    pubDate: get('pubDate'),
    description: desc.slice(0, 350),
    source:  get('source'),
  };
}

async function fetchFeed(feed) {
  const url = `https://news.google.com/rss?hl=${feed.lang}&gl=${feed.gl}&ceid=${feed.gl}:${feed.lang.split('-')[0]}`;
  try {
    const res = await fetch(url, {
      signal: AbortSignal.timeout(10_000),
      headers: { 'User-Agent': 'WorldNewsMap/1.0' },
    });
    if (!res.ok) return [];
    const xml = await res.text();

    const items = xml.split('<item>').slice(1);
    const articles = [];

    for (const itemXml of items) {
      const item = parseItem(itemXml);
      if (!item.title || item.title.length < 10) continue;

      const text = `${item.title} ${item.description || ''}`;

      // ★ GÉOLOC PAR SUJET — si un lieu est détecté dans le titre
      const geo = extractGeo(text);

      let lat, lon, geoName;
      if (geo) {
        // Lieu trouvé dans le titre → punaise sur le SUJET
        lat = geo.lat;
        lon = geo.lon;
        geoName = geo.name;
      } else {
        // Pas de lieu clair → fallback : position aléatoire dans le pays du flux
        lat = +(feed.lat + (rnd() - 0.5) * feed.r * 1.4).toFixed(3);
        lon = +(feed.lng + (rnd() - 0.5) * feed.r * 1.4).toFixed(3);
        geoName = feed.gl;
      }

      const theme = classifyTheme(text);
      const pubDate = item.pubDate ? new Date(item.pubDate).toISOString().slice(0, 10) : '';

      articles.push({
        url:         item.link,
        title:       item.title,
        source:      item.source || feed.gl,
        description: item.description,
        lat,
        lon,
        geoName,
        theme,
        color:       THEME_COLORS[theme],
        date:        pubDate,
        dataSource:  geo ? 'rss-geo' : 'rss-country',
        feedCountry: feed.code,
      });
    }

    return articles;
  } catch (err) {
    console.warn(`  RSS ${feed.code}: ${err.message}`);
    return [];
  }
}

export async function fetchAllRSS() {
  console.log('[RSS] Chargement de', FEEDS.length, 'flux...');
  seed = 777; // reset seed pour résultats stables

  const results = await Promise.allSettled(FEEDS.map(f => fetchFeed(f)));
  let all = [];
  let ok = 0, geoCount = 0;
  for (const r of results) {
    if (r.status === 'fulfilled' && r.value.length > 0) {
      all = all.concat(r.value);
      ok++;
    }
  }

  // Déduplique par URL
  const seen = new Set();
  all = all.filter(a => {
    if (seen.has(a.url)) return false;
    seen.add(a.url);
    return true;
  });

  geoCount = all.filter(a => a.dataSource === 'rss-geo').length;
  console.log(`[RSS] ✅ ${all.length} articles (${geoCount} géolocalisés par sujet, ${all.length - geoCount} par pays source) — ${ok}/${FEEDS.length} flux OK`);
  return all;
}
