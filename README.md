# Quant — Algorithme de Trading Quantitatif pour indices synthétiques Deriv

Moteur de backtest modulaire en Python pour les indices synthétiques du broker
Deriv (Volatility, Crash/Boom, Jump, Step, High-Frequency), alimenté en temps
réel par l'**API WebSocket publique** `wss://api.derivws.com/trading/v1/options/ws/public` —
aucun compte requis, les données sont publiques.

## Fonctionnalités

- **Client WebSocket Deriv** ([quant/deriv.py](quant/deriv.py)) : connexion,
  listing de tous les indices synthétiques actifs (hors paniers de marchés),
  téléchargement d'historique OHLCV.
- **Stratégies prêtes** ([quant/strategy.py](quant/strategy.py)) :
  - Croisement de moyennes mobiles (trend-following)
  - Réversion RSI (Wilder)
  - Confluence RSI + moyennes mobiles
- **Moteur de backtest** ([quant/backtest.py](quant/backtest.py)) : commission,
  slippage, position tout-aller long/short, registre de trades, sorties
  automatiques au SL/TP et stop suiveur basé sur l'ATR. Le RSI utilise un SL
  de 1,5×ATR et un TP de 3×ATR; le croisement MA utilise 2×ATR et 3×ATR.
  La confluence utilise les obstacles techniques et exige un ratio rendement/
  risque d'au moins 2.
- **Métriques** ([quant/metrics.py](quant/metrics.py)) : CAGR, Sharpe, Sortino,
  Max drawdown, win rate, profit factor.
- **Scan systématique** ([run_all.py](run_all.py)) : teste **tous** les indices
  synthétiques en une passe et trie les combos symbole/stratégie par Sharpe.

## Installation

```bash
pip install -r requirements.txt   # numpy, pandas, websockets, flask, flask-cors
```

## Utilisation

### Dashboard live (positions et analyses en direct)

```bash
python app.py
```

Puis ouvrez **http://127.0.0.1:5000** dans votre navigateur. Le dashboard affiche
en temps réel :

- Tous les indices synthétiques actifs transmis par Deriv, sans les paniers Forex/commodités
- Le choix du capital initial et de sa devise avant l'ouverture de positions
- L'installation du dashboard comme application mobile depuis le navigateur
- **Équité / Cash** avec mini-graphe de la courbe d'équité
- **Positions ouvertes** (sens, prix d'entrée, prix actuel, PnL non réalisé)
- **Derniers signaux** générés par les stratégies (avec raison, SL et TP)
- Le bouton d'arrêt ferme les positions au dernier cours connu
- **Journal** des événements (ouverture/fermeture de position, statut connexion)

Le flux temps réel passe par **SSE** (`/api/events`) alimenté par le moteur
`LiveEngine` ([quant/live_engine.py](quant/live_engine.py)) qui se connecte à la
WebSocket Deriv et pousse chaque tick/position/signal vers le navigateur.

API JSON complémentaire :

- `GET /api/state` — état courant (cash, positions, historique d'équité)
- `GET/POST /api/strategies` — lire/modifier les paramètres (RSI, MA, symboles)
- `POST /api/stop` — arrêter le moteur

### Découvrir les symboles disponibles

```bash
python run_all.py --list-only
```

### Backtest sur un indice (ex: Volatility 75)

```bash
python -m quant.main --deriv R_75 --granularity 3600
python -m quant.main --deriv R_75 --strategy croisement_ma
python -m quant.main --deriv R_75 --granularity 300 --count 5000
```

### Scanner tous les indices synthétiques

```bash
python run_all.py                          # toutes les stratégies
python run_all.py --granularity 300        # bougies de 5 min
python run_all.py --strategy rsi_reversion
python run_all.py --symbols R_75,R_50,R_25
```

### Sans réseau (données synthétiques de démonstration)

```bash
python -m quant.main
python -m quant.main --csv mon_fichier.csv
```

## Indices synthétiques Deriv (les symboles "R_" / RD / V kés)

| Famille | Symboles | Volatilité (annuelle) |
|---|---|---|
| Volatility | `R_10`, `R_25`, `R_50`, `R_75`, `R_100` | 10%, 25%, 50%, 75%, 100% |
| Volatility (step) | `RD0.1`, `RD0.5`, `RD1` | idem, pas discrétisés 0.1/0.5/1 USD |
| Jump | `JD10` … `JD300` | jumps aléatoires |
| Crash/Boom | `CRASH500`, `CRASH1000`, `CRASH2000`, `CRASH5000` ; `BOOM1000` … `BOOM5000` | spikes |
| High-Frequency | `HF01` … `HF05` | très haute fréquence |
| Step Index | `STEP80` … `STEP300` | mouvement en escalier (déf. 0.1) |

## Granularités supportées

`60`, `120`, `180`, `300` (5 min), `600`, `900`, `1800`, `3600` (1 h),
`14400` (4 h), `28800`, `86400` (1 j) — en secondes.

## Exemple de sortie

```
Symbol       Stratégie                 CAGR     Sharpe   Sortino    MaxDD   Win%     PF  Trades
═══════════════════════════════════════════════════════════════════════════════════════════════════
R_75         RSI réversion (14/30/50)  45.2%   1.87      2.03    -18.4%   43.1%   1.92    412
R_50         Croisement MA (20/50)     33.8%   1.42      1.66    -22.0%   48.2%   1.71    87
...
```

> Ordre d'idée uniquement : les chiffres exacts dépendent de la période
> (les indices synthétiques sont continus, 24/7) et des paramètres.

## Personnaliser

Ajouter une stratégie dans [quant/strategy.py](quant/strategy.py) en sous-classant
`Strategy` :

```python
from quant.strategy import Strategy

class MyStrategy(Strategy):
    def __init__(self, data, ...):
        super().__init__(data)
        # pré-calculer les indicateurs (vectorisés)

    def next_signal(self) -> int:
        # retourner 1 (long), -1 (short), 0 (à plat) à la barre self.i
```

## Limites / avertissements

- **Backtest ≠ futur** : sur-performance passée sur un indice n'est pas une
  garantie. Toujours valider hors-échantillon (walk-forward).
- Les frais sont modélisés (commission + slippage), mais le coût réel dépend
  du spread du broker.
- Le scan systématique court après la sur-optimisation ; regardez la robustesse
  (test avec différents `--count`, abstenez-vous d'uniquement prendre le top).
- Ce projet est **éducatif**. Ce n'est pas un conseil en investissement.

## Structure

```
quant/
├── __init__.py      # exports public
├── backtest.py      # moteur de backtest
├── data.py          # données synthétiques + CSV
├── deriv.py         # client API WebSocket Deriv
├── indicators.py    # SMA, EMA, RSI, MACD, Bollinger, ATR
├── main.py          # CLI backtest simple
├── metrics.py       # métriques de perf
└── strategy.py      # stratégies
run_all.py           # scan de tous les indices
requirements.txt
```
