// src/rss.js — Google News RSS (32 pays, gratuit, illimité)
// Géolocalise chaque article par SON SUJET (pas par le pays du flux)

import { extractGeo } from './geoExtract.js';

const FEEDS = [
  { code: 'US', lang: 'en',  gl: 'US', name: 'United States' },
  { code: 'GB', lang: 'en',  gl: 'GB', name: 'United Kingdom' },
  { code: 'CA', lang: 'en',  gl: 'CA', name: 'Canada' },
  { code: 'AU', lang: 'en',  gl: 'AU', name: 'Australia' },
  { code: 'IN', lang: 'en',  gl: 'IN', name: 'India' },
  { code: 'FR', lang: 'fr',  gl: 'FR', name: 'France' },
  { code: 'DE', lang: 'de',  gl: 'DE', name: 'Germany' },
  { code: 'IT', lang: 'it',  gl: 'IT', name: 'Italy' },
  { code: 'ES', lang: 'es',  gl: 'ES', name: 'Spain' },
  { code: 'BR', lang: 'pt-BR', gl: 'BR', name: 'Brazil' },
  { code: 'MX', lang: 'es',  gl: 'MX', name: 'Mexico' },
  { code: 'AR', lang: 'es',  gl: 'AR', name: 'Argentina' },
  { code: 'JP', lang: 'ja',  gl: 'JP', name: 'Japan' },
  { code: 'KR', lang: 'ko',  gl: 'KR', name: 'South Korea' },
  { code: 'CN', lang: 'zh-CN', gl: 'CN', name: 'China' },
  { code: 'RU', lang: 'ru',  gl: 'RU', name: 'Russia' },
  { code: 'TR', lang: 'tr',  gl: 'TR', name: 'Turkey' },
  { code: 'PL', lang: 'pl',  gl: 'PL', name: 'Poland' },
  { code: 'NL', lang: 'nl',  gl: 'NL', name: 'Netherlands' },
  { code: 'SE', lang: 'sv',  gl: 'SE', name: 'Sweden' },
  { code: 'NG', lang: 'en',  gl: 'NG', name: 'Nigeria' },
  { code: 'ZA', lang: 'en',  gl: 'ZA', name: 'South Africa' },
  { code: 'EG', lang: 'ar',  gl: 'EG', name: 'Egypt' },
  { code: 'SA', lang: 'ar',  gl: 'SA', name: 'Saudi Arabia' },
  { code: 'IL', lang: 'he',  gl: 'IL', name: 'Israel' },
  { code: 'PK', lang: 'en',  gl: 'PK', name: 'Pakistan' },
  { code: 'ID', lang: 'id',  gl: 'ID', name: 'Indonesia' },
  { code: 'TH', lang: 'th',  gl: 'TH', name: 'Thailand' },
  { code: 'PH', lang: 'en',  gl: 'PH', name: 'Philippines' },
  { code: 'UA', lang: 'uk',  gl: 'UA', name: 'Ukraine' },
  { code: 'CO', lang: 'es',  gl: 'CO', name: 'Colombia' },
  { code: 'KE', lang: 'en',  gl: 'KE', name: 'Kenya' },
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

// Classification par mots-clés (multilingue) - même logique que l'ancien server.js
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
      
      // ★ GÉOLOC PAR SUJET — pas par pays du flux !
      const geo = extractGeo(text);
      if (!geo) continue;  // pas de lieu détecté → on skip

      const theme = classifyTheme(text);
      const pubDate = item.pubDate ? new Date(item.pubDate).toISOString().slice(0, 10) : '';

      articles.push({
        url:         item.link,
        title:       item.title,
        source:      item.source || feed.name,
        description: item.description,
        lat:         geo.lat,
        lon:         geo.lon,
        geoName:     geo.name,
        theme,
        color:       THEME_COLORS[theme],
        date:        pubDate,
        dataSource:  'rss',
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

  const results = await Promise.allSettled(FEEDS.map(f => fetchFeed(f)));
  let all = [];
  let ok = 0;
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

  console.log(`[RSS] ✅ ${all.length} articles géolocalisés par sujet (${ok}/${FEEDS.length} flux OK)`);
  return all;
}
