# Déploiement — GitHub + Vercel

Le projet se déploie en deux parties :

| Composant | Plateforme | Rôle |
|---|---|---|
| **Frontend** (`frontend/`) | GitHub Pages (ou Vercel static) | Dashboard live : WebSocket Deriv côté navigateur |
| **API backend** (`api/`) | Vercel (Python serverless) | Backtest, OHLCV, scan multi-symboles |

> Le temps réel (ticks Deriv) passe **directement du navigateur à Deriv** :
> aucune fonction serverless persistante n'est nécessaire. Les fonctions
> Vercel ne servent qu'au backtest à la demande.

---

## 1. Pousser sur GitHub

```bash
cd Quant
git init
git add .
git commit -m "Quant : trading live Deriv + backtest serverless"
git branch -M main
git remote add origin https://github.com/<ton-user>/<ton-repo>.git
git push -u origin main
```

## 2. Déployer le backend sur Vercel

1. Aller sur [vercel.com](https://vercel.com) → **Add New Project**
2. **Import** du repo GitHub
3. Framework preset : **Other** (aucun)
4. Root directory : la racine du repo (`Quant/`)
5. Build & dev command : *vide*
6. Output directory : *vide*
7. **Deploy**

Vercel détecte :
- `api/index.py` (Flask) → fonction serverless, exposée sur `/api/*`
- `frontend/` → site statique servi à la racine

À la fin, tu obtiens une URL du type `https://<projet>.vercel.app`.

> L'URL du dashboard Vercel est déjà fonctionnelle : frontend + API sur le
> même domaine, aucun réglage supplémentaire.

## 3. (Option) Frontend sur GitHub Pages + API sur Vercel

Si tu préfères héberger le front sur GitHub Pages :

1. **Activer Pages** : Settings → Pages → Source : *GitHub Actions*
2. Le workflow `.github/workflows/deploy-pages.yml` déploie `frontend/`
3. Dans **Settings → Secrets and variables → Actions → Variables**, créer :
   - Nom : `API_BASE`
   - Valeur : `https://<projet>.vercel.app` (URL Vercel de l'étape 2)
4. Le workflow génère `config.js` avec cette valeur → le front Pages
   appelle l'API Vercel en cross-origin (CORS déjà activé côté API).

Sinon, pour pointer l'API manuellement sans variable d'environnement,
ouvrir simplement `https://<pages>.github.io/<repo>/?api=https://<projet>.vercel.app`.

## 4. Vérifier le déploiement

```bash
curl https://<projet>.vercel.app/api/health
# → {"status":"ok","ts":"..."}

curl "https://<projet>.vercel.app/api/backtest?symbol=R_75&strategy=rsi_reversion&granularity=3600&count=1500"
# → métriques + courbe d'équité + trades
```

Ouvrir `https://<projet>.vercel.app` → sélectionner un marché →
**Souscrire aux ticks** : le dashboard affiche les prix live, les signaux
RSI/MA et les positions simulées.

---

## Limites Vercel (à connaître)

- **Fonction serverless = 60 s max** (`maxDuration: 60` dans `vercel.json`) :
  le scan multi-symboles est limité à 20 symboles / appel.
- **Pas de WebSocket server→client persistant** : le flux de ticks Deriv est
  géré par le navigateur (connecté en direct à
  `wss://api.derivws.com/trading/v1/options/ws/public`).
- Les positions simulées ne sont **pas persistées** : elles vivent le temps de
  la page ouverte (comptabilité de démonstration, aucun ordre réel n'est envoyé).
