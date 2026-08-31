import express from 'express';
import { fileURLToPath } from 'url';
import { dirname } from 'path';

const __dirname = dirname(fileURLToPath(import.meta.url));
const app = express();
const PORT = process.env.PORT || 3000;

app.use(express.static(__dirname));

app.get('/api/gdelt', async (req, res) => {
  const { url } = req.query;
  if (!url || typeof url !== 'string')
    return res.status(400).json({ error: 'Paramètre "url" manquant' });

  let target;
  try { target = new URL(url); }
  catch { return res.status(400).json({ error: 'URL invalide' }); }

  if (target.hostname !== 'api.gdeltproject.org')
    return res.status(403).json({ error: 'Seul api.gdeltproject.org est autorisé' });

  try {
    const upstream = await fetch(target.toString(), {
      headers: { 'User-Agent': 'WorldNewsMap/1.0' },
    });
    if (!upstream.ok)
      return res.status(upstream.status).json({ error: `GDELT a répondu ${upstream.status}` });

    const body = await upstream.text();
    res.setHeader('Cache-Control', 'public, max-age=600');
    res.setHeader('Content-Type', 'application/json; charset=utf-8');
    res.setHeader('Access-Control-Allow-Origin', '*');
    return res.status(200).send(body);
  } catch (err) {
    return res.status(502).json({ error: 'GDELT injoignable', detail: String(err) });
  }
});

app.listen(PORT, () => console.log(`WorldNewsMap sur le port ${PORT}`));
