"""Script principal : backtest sur données Deriv ou de démonstration.

Modes :
    python -m quant.main                      # démo : données synthétiques
    python -m quant.main --deriv R_75        # indice synthétique Deriv
    python -m quant.main --deriv R_75 --granularity 300  # bougies 5 min
    python -m quant.main --list-symbols       # affiche les symboles disponibles
    python -m quant.main --csv data.csv       # fichier CSV local

Exemples de symboles Deriv (indices synthétiques) :
    R_75   : Volatility 75   (équivalent V75)
    R_50   : Volatility 50  (équivalent V50)
    R_25   : Volatility 25
    R_10   : Volatility 10
    R_100  : Volatility 100
    RD0.1  : Volatility 10 (Step Index)
    RD0.5  : Volatility 50 (Step Index)
    RD1    : Volatility 100 (Step Index)
    stepindices: STEP80, STEP100, STEP120, STEP150, STEP200, STEP250, STEP300
    CRASH500, CRASH1000, CRASH2000, CRASH5000 : Crash/Boom
    BOOM1000, BOOM2000, BOOM3000, BOOM5000 : Boom indices
    JD10, JD30, JD50, JD75, JD100, JD150, JD200, JD250, JD300 : Jump indices
    HF01, HF02, HF03, HF04, HF05 : High-Frequency indices
"""

from __future__ import annotations

import argparse
import sys

import pandas as pd

from quant.data import generate_ohlcv, load_csv
from quant.strategy import MACrossoverStrategy, RSIReversionStrategy
from quant.backtest import Backtest

STRATEGIES = {
    "croisement_ma": lambda data, params: MACrossoverStrategy(
        data, params.get("short_window", 20), params.get("long_window", 50)
    ),
    "rsi_reversion": lambda data, params: RSIReversionStrategy(
        data, params.get("rsi_period", 14),
        params.get("oversold", 30.0), params.get("exit_level", 50.0)
    ),
}


# --- Choix de la stratégie et paramètres ---
STRATEGY_CHOICES = list(STRATEGIES.keys())
DEFAULT_STRATEGY = "rsi_reversion"

DEFAULT_PARAMS = {
    "croisement_ma": {
        "short_window": 20,
        "long_window": 50,
        "commission": 0.001,
        "slippage": 0.0005,
    },
    "rsi_reversion": {
        "rsi_period": 14,
        "oversold": 30.0,
        "exit_level": 50.0,
        "commission": 0.001,
        "slippage": 0.0005,
    },
}


def load_data(args: argparse.Namespace) -> pd.DataFrame:
    """Charge les données selon les arguments CLI."""
    if args.list_symbols:
        _list_deriv_symbols(args)
        sys.exit(0)

    if args.csv:
        data = load_csv(args.csv)
        print(f"[CSV]  {len(data)} barres chargées : {data.index[0].date()} -> {data.index[-1].date()}")
        return data

    if args.deriv:
        from quant.deriv import DerivClient, DerivError, run, fetch_ohlcv

        symbol = args.deriv.upper()
        granularity = args.granularity
        count = args.count

        print(f"[DERIV] Connexion à api.derivws.com …")
        print(f"[DERIV] Téléchargement : {symbol} | "
              f"granularité = {granularity}s | count = {count}")
        try:
            data = run(fetch_ohlcv, symbol, count=count,
                       granularity=granularity)
            print(f"[DERIV] {len(data)} barres : {data.index[0].date()} "
                  f"-> {data.index[-1].date()}")
            return data
        except DerivError as e:
            print(f"[DERIV ERREUR] {e}")
            print("[INFO] Vérifiez votre connexion internet ou réessayez plus tard.")
            print("[INFO] Données de démonstration utilisées à la place.")
            return None
        except KeyboardInterrupt:
            print("[INFO] Interrompu par l'utilisateur.")
            sys.exit(1)

    # --- Données synthétiques (fallback / démo) ---
    n = args.n_bars or 1260
    data = generate_ohlcv(n=n, mu=0.12, sigma=0.20)
    print(f"[DEMO] {n} barres synthétiques générées : "
          f"{data.index[0].date()} -> {data.index[-1].date()}")
    return data


def _list_deriv_symbols(args: argparse.Namespace) -> None:
    """Affiche les symboles Deriv disponibles."""
    import asyncio
    from quant.deriv import DerivClient, DerivError

    async def _do():
        client = DerivClient()
        try:
            await client.connect()
            ok = await client.verify_connection()
            print(f"[DERIV] Connecté : {ok}")
            syms = await client.active_symbols()
            print(f"[DERIV] {len(syms)} symboles disponibles.\n")
            df = client.filter_synthetic(syms)
            if df.empty:
                print("Aucun symbole synthétique trouvé.")
                return
            print(df[["symbol", "display_name"]].to_string(index=False))
        except DerivError as e:
            print(f"[DERIV ERREUR] {e}")
        finally:
            await client.close()

    asyncio.run(_do())


def run_backtest(data: pd.DataFrame, strategy_name: str,
                 params: dict) -> dict:
    """Construit la stratégie, lance le backtest, retourne les résultats."""
    factory = STRATEGIES[strategy_name]
    strategy = factory(data, params)
    bt = Backtest(
        strategy=strategy,
        data=data,
        initial_capital=(args.capital if args else 10_000.0),
        commission=params["commission"],
        slippage=params["slippage"],
    )
    curve, trades = bt.run()
    stats = bt.performance()
    return stats, curve, trades


def print_stats(name: str, stats: dict, trades) -> None:
    """Affiche joliment les métriques de performance."""
    print(f"\n{'='*60}")
    print(f"  {name.upper()}")
    print(f"{'='*60}")
    print(f"  Capital initial          : {stats['initial_capital']:,.2f}")
    print(f"  Capital final            : {stats['final_equity']:,.2f}")
    print(f"  Rendement total          : {stats['total_return']:+.2%}")
    print(f"  CAGR                     : {stats['cagr']:+.2%}")
    print(f"  Sharpe ratio             : {stats['sharpe']:.2f}")
    print(f"  Sortino ratio            : {stats['sortino']:.2f}")
    print(f"  Max drawdown             : {stats['max_drawdown']:.2%}")
    print(f"  Nombre de trades         : {stats.get('n_trades', 0)}")
    print(f"  Taux de réussite          : {stats.get('win_rate', 0):.2%}")
    print(f"  Profit factor            : {stats.get('profit_factor', 0):.2f}")
    print(f"  PnL moyen/trade          : {stats.get('avg_pnl', 0):+.2f}")
    print(f"  Durée moyenne (jours)    : {stats.get('avg_holding_days', 0):.1f}")

    trades_df = trades.to_dataframe()
    if not trades_df.empty:
        print(f"\n  -- 5 derniers trades --")
        cols = ["direction", "entry_date", "exit_date", "pnl", "pnl_pct"]
        available = [c for c in cols if c in trades_df.columns]
        print(trades_df[available].tail(5).to_string(index=False))

    print()


# ---------------------------------------------------------------------------
# Parser CLI
# ---------------------------------------------------------------------------
parser = argparse.ArgumentParser(
    prog="quant",
    description="Algorithme de trading quantitatif sur indices Deriv.",
    formatter_class=argparse.RawDescriptionHelpFormatter,
    epilog=__doc__,
)
parser.add_argument(
    "--deriv", type=str, metavar="SYM",
    help="Symbole Deriv à tester (ex: R_75, R_50, R_25, HF01, JD75, CRASH1000, BOOM3000)."
)
parser.add_argument(
    "--granularity", "-g", type=int, default=3600,
    metavar="N",
    help="Granularité des bougies en secondes (défaut: 3600 = 1h). "
         "Options : 60, 120, 180, 300, 600, 900, 1800, 3600, 14400, 28800, 86400."
)
parser.add_argument(
    "--count", "-c", type=int, default=5000,
    metavar="N",
    help="Nombre de bougies à récupérer (défaut: 5000)."
)
parser.add_argument(
    "--csv", type=str, metavar="FILE",
    help="Fichier CSV local (colonnes: open, high, low, close, volume)."
)
parser.add_argument(
    "--list-symbols", action="store_true",
    help="Affiche les symboles Deriv disponibles et quitte."
)
parser.add_argument(
    "--strategy", "-s",
    choices=STRATEGY_CHOICES,
    default=DEFAULT_STRATEGY,
    help="Stratégie à utiliser (défaut: %(default)s)."
)
parser.add_argument(
    "--capital", type=float, default=10_000.0,
    metavar="X",
    help="Capital initial en devise (défaut: 10000)."
)
parser.add_argument(
    "--commission", type=float, default=0.001,
    metavar="RATE",
    help="Commission proportionnelle (ex: 0.001 = 10 bp, défaut: 0.001)."
)
parser.add_argument(
    "--n-bars", type=int, default=1260,
    metavar="N",
    help="Nombre de barres de données synthétiques (défaut: 1260 ≈ 5 ans)."
)
args = parser.parse_args()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    print("╔══════════════════════════════════════════════╗")
    print("║    QUANT - Algorithme de Trading Quantitatif ║")
    print("╚══════════════════════════════════════════════╝\n")

    data = load_data(args)

    if data is None:
        print("[INFO] Utilisation des données synthétiques (échec Deriv).")
        data = generate_ohlcv(n=args.n_bars or 1260)
        print(f"[DEMO] {len(data)} barres : {data.index[0].date()} -> {data.index[-1].date()}")

    params = DEFAULT_PARAMS[args.strategy].copy()
    params["commission"] = args.commission

    source = f"Deriv ({args.deriv})" if args.deriv else "données synthétiques"
    if args.strategy == "croisement_ma":
        strategy_label = (f"Croisement MA {params['short_window']}"
                          f"/{params['long_window']}")
    else:
        strategy_label = (f"RSI réversion (période {params['rsi_period']}, "
                          f"survente {params['oversold']}, "
                          f"sortie {params['exit_level']})")

    print(f"Stratégie : {strategy_label}")
    print(f"Source    : {source}\n")

    stats, curve, trades = run_backtest(data, args.strategy, params)
    print_stats(strategy_label, stats, trades)

    # Export
    out_equity = f"equity_{args.deriv or 'synthetic'}_{args.strategy}.csv"
    curve.to_csv(out_equity)
    trades_df = trades.to_dataframe()
    out_trades = f"trades_{args.deriv or 'synthetic'}_{args.strategy}.csv"
    trades_df.to_csv(out_trades, index=False)
    print(f"Fichiers exportés : {out_equity} | {out_trades}")
