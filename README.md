# World News Map

Carte du monde de l'actualité : chaque article est placé là où l'histoire se passe.

## Comment ça marche

- **`pipeline/collect.py`** — toutes les heures, récupère les articles de GDELT (toutes les 15 min) et de Google News (≈ 1 400 fils, dont la presse locale ville par ville), les place sur la carte et les classe par thème.
- **Aperçus** — `collect.py` lit aussi, pour chaque article, le court résumé que le journal publie pour les aperçus de lien (`og:description`), sans charger le reste de la page.
- **`pipeline/translate.py`** — traduit titres et aperçus en français et en anglais avec Argos Translate (open source, hors ligne, gratuit), réparti sur 4 machines en parallèle. Seuls les nouveaux textes sont traduits à chaque passage ; sur Chrome ordinateur, le navigateur complète ce qui reste.
- **`pipeline/stories.py`** — regroupe les articles qui parlent du même événement (« 40 journaux en parlent »), repère les lieux où la couverture explose (`trending.json`, badge « En hausse »). Lancé automatiquement à la fin de `translate.py merge`.
- **Images** — `collect.py` lit aussi l'image d'aperçu publiée par le journal (`og:image`, comme pour un partage de lien). Ce sont les images des journaux : à revoir (droits, partenariats) avant la version avec publicité.
- **« Pour toi »** (`web/`, moteur `algo.js` intégré à la page) — flux et tri des lieux qui apprennent de ce que fait le lecteur (ouvertures, temps passé, filtres, « plus / moins de ça »). Le profil reste dans le navigateur de la personne : rien n'est envoyé. Un tiers du flux est réservé à « l'essentiel du jour » et aux découvertes, et aucun article n'est jamais caché.
- **`web/`** — le site (une seule page `index.html` + fonds de carte et noms de lieux).
- **`.github/workflows/collect.yml`** — le robot GitHub qui fait tout ça toutes les heures (collecte → traduction ×4 → publication) et publie site + données sur la branche `gh-pages`.
- **`.github/workflows/unpack.yml`** — déposer un `worldnewsmap-bundle.zip` à la racine du dépôt le décompresse et relance une collecte.

## Mise en route (une seule fois)

1. **Settings → Actions → General** : vérifier que les Actions sont autorisées, et en bas « Workflow permissions » → **Read and write permissions**.
2. **Actions → Collect news → Run workflow** pour lancer la première collecte (elle reconstruit la dernière semaine : compter 1 h à 1 h 30).
3. **Settings → Pages** : Source « Deploy from a branch », branche **`gh-pages`**, dossier `/ (root)`.
4. Le site est en ligne sur `https://thomitoka.github.io/Worldnewsmap/` et se met à jour tout seul toutes les heures.

## À savoir

- **Dépôt privé** : GitHub Pages n'est gratuit que pour les dépôts publics, et les Actions d'un dépôt privé sont limitées à 2 000 min/mois (une collecte horaire en consomme ≈ 7 000). En dépôt **public**, tout est gratuit et illimité.
- **Poids** : ≈ 200 Mo de données par mise à jour (24 h complètes + 7 jours). Pour une grosse audience, passer les données sur un stockage dédié (Cloudflare R2, gratuit jusqu'à 10 Go).
- **Carte des rues** (zoom très proche) : tuiles OpenStreetMap. Leurs serveurs gratuits ne sont pas faits pour une app à fort trafic : prévoir un fournisseur (MapTiler, Stadia…) avant le lancement public, à régler via `window.WNM_CONFIG = { streetTiles: "https://…/{z}/{x}/{y}.png" }` dans `index.html`.
- **Crédits** : GDELT Project, Google News, GeoNames (CC BY 4.0), Argos Translate / OPUS-MT (CC BY 4.0), OpenStreetMap (ODbL).


## Careful translation of the big stories (refine.py)

The offline translator is literal. For stories covered by several newspapers, `refine.py` asks a language
model (Claude Haiku, `WNM_LLM_MODEL`) to rewrite the French and English headline from the original + the
machine draft. Needs the repository secret `ANTHROPIC_API_KEY`; without it nothing changes.
At most `WNM_LLM_MAX` (250) new headlines per run; already refined ones are remembered in `refined.json`.
NLLB was not used: its licence (CC-BY-NC) forbids commercial use.

Free engine: with the secrets `AZURE_TRANSLATOR_KEY` and `AZURE_TRANSLATOR_REGION` (Azure Translator, F0 free tier,
2 million characters a month), `refine.py` translates the top headlines into French at no cost, within a
character budget per run (2400) and per month (1.8 million). The usage is kept in `refined.json` (`_usage`).

No-card engine: `WNM_MADLAD=1` (set in the workflow) makes `refine.py` translate the top headlines into French with
MADLAD-400 3B (Apache 2.0, free, CTranslate2 int8), downloaded once from Hugging Face and cached by the workflow.
If the download or the model fails, the step is skipped and the site keeps the offline translation.
