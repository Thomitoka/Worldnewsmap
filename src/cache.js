// src/cache.js — Cache unifié, dédupliqué par URL

const MAX_SIZE = 15_000;
const store = new Map(); // url → article

// Couleurs par thème
const THEME_COLORS = {
  conflit:   '#ff1e3c',
  politique: '#2e7dff',
  economie:  '#00d97e',
  climat:    '#ffc400',
  societe:   '#c74dff',
  sport:     '#ff8a1e',
};

export function merge(articles) {
  for (const art of articles) {
    if (!art.url || art.lat == null || art.lon == null) continue;
    // Assure une couleur
    if (!art.color) art.color = THEME_COLORS[art.theme] || THEME_COLORS.general;
    // Timestamp numérique pour le tri
    if (!art.ts) art.ts = art.date ? new Date(art.date).getTime() : Date.now();
    // Ne pas écraser un article existant (premier arrivé = conservé)
    if (!store.has(art.url)) store.set(art.url, art);
  }

  // Élagage FIFO si trop plein
  if (store.size > MAX_SIZE) {
    let excess = store.size - MAX_SIZE;
    for (const key of store.keys()) {
      store.delete(key);
      if (--excess <= 0) break;
    }
  }
}

export function getAll() {
  return [...store.values()];
}

export function size() {
  return store.size;
}

export function clear() {
  store.clear();
}
