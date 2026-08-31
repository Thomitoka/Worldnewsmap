// src/gdelt.js — Fetch GDELT Events 2.0 (fichiers bruts, géoloc native par sujet)

import { createRequire } from 'module';
const require = createRequire(import.meta.url);
const AdmZip = require('adm-zip');

const LASTUPDATE_URL = 'http://data.gdeltproject.org/gdeltv2/lastupdate.txt';
const MAX_ROWS = 5000;

// Couleurs par thème (français, identiques au frontend)
const THEME_COLORS = {
  conflit:   '#ff1e3c',
  politique: '#2e7dff',
  economie:  '#00d97e',
  climat:    '#ffc400',
  societe:   '#c74dff',
  sport:     '#ff8a1e',
};

// QuadClass → thème (noms français)
const QUAD_THEME = { '1': 'politique', '2': 'economie', '3': 'politique', '4': 'conflit' };

// EventBaseCode (2 premiers chiffres) → thème spécifique
const CODE_THEME = {
  '13': 'conflit', '14': 'conflit', '15': 'conflit',
  '16': 'conflit', '17': 'conflit', '18': 'conflit',
  '19': 'conflit', '20': 'conflit',
  '06': 'economie',  '07': 'economie',
};

function titleFromUrl(url) {
  try {
    const segments = new URL(url).pathname
      .split('/').filter(s => s.length > 3 && !/^\d{4,}$/.test(s));
    const slug = segments.at(-1) || segments.at(-2) || '';
    return slug
      .replace(/\.(html?|php|aspx?)$/i, '')
      .replace(/[-_]/g, ' ')
      .replace(/\d{6,}/g, '')
      .replace(/\s+/g, ' ')
      .trim()
      .split(' ').filter(Boolean)
      .map(w => w[0].toUpperCase() + w.slice(1))
      .join(' ') || 'News Article';
  } catch { return 'News Article'; }
}

function sourceFromUrl(url) {
  try { return new URL(url).hostname.replace(/^www\./, ''); }
  catch { return 'unknown'; }
}

function getTheme(quadClass, eventBaseCode) {
  const code2 = (eventBaseCode || '').slice(0, 2);
  return CODE_THEME[code2] || QUAD_THEME[String(quadClass)] || 'general';
}

export async function fetchGDELT() {
  try {
    // 1. Récupère l'index des derniers fichiers (toutes les 15 min)
    const indexRes = await fetch(LASTUPDATE_URL, { signal: AbortSignal.timeout(10_000) });
    if (!indexRes.ok) throw new Error(`lastupdate HTTP ${indexRes.status}`);
    const indexText = await indexRes.text();

    // 2. Trouve le fichier Events (.export.CSV.zip)
    const exportLine = indexText.split('\n').find(l => l.includes('.export.CSV.zip'));
    if (!exportLine) throw new Error('Fichier export introuvable');
    const exportUrl = exportLine.trim().split(/\s+/).find(p => p.startsWith('http'));
    if (!exportUrl) throw new Error('URL export invalide');

    // 3. Télécharge le ZIP
    const zipRes = await fetch(exportUrl, { signal: AbortSignal.timeout(30_000) });
    if (!zipRes.ok) throw new Error(`ZIP HTTP ${zipRes.status}`);
    const zipBuffer = Buffer.from(await zipRes.arrayBuffer());

    // 4. Décompresse
    const zip  = new AdmZip(zipBuffer);
    const entry = zip.getEntries()[0];
    if (!entry) throw new Error('ZIP vide');
    const csv = zip.readAsText(entry, 'utf8');

    // 5. Parse (tab-separated)
    const articles = [];
    const seen = new Set();
    const rows = csv.split('\n');

    for (let i = 0; i < Math.min(rows.length, MAX_ROWS); i++) {
      const c = rows[i].split('\t');
      if (c.length < 58) continue;

      const lat = parseFloat(c[53]); // ActionGeo_Lat
      const lon = parseFloat(c[54]); // ActionGeo_Long
      if (!lat || !lon || isNaN(lat) || isNaN(lon)) continue;

      const url = c[57]?.trim();
      if (!url?.startsWith('http') || seen.has(url)) continue;
      seen.add(url);

      const ds = c[1]?.trim();
      const date = (ds?.length === 8)
        ? `${ds.slice(0,4)}-${ds.slice(4,6)}-${ds.slice(6,8)}`
        : new Date().toISOString().slice(0, 10);

      const theme = getTheme(c[29], c[27]);
      articles.push({
        url,
        title:      titleFromUrl(url),
        source:     sourceFromUrl(url),
        description:'',
        lat,
        lon,
        geoName:    c[50]?.trim() || '',
        theme,
        color:      THEME_COLORS[theme] || '#2e7dff',
        date,
        dataSource: 'gdelt',
      });
    }

    console.log(`[GDELT] ✅ ${articles.length} articles (${rows.length} lignes)`);
    return articles;

  } catch (err) {
    console.error('[GDELT] ❌', err.message);
    return [];
  }
}
