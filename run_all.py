"""Backtest et scan systématique sur tous les indices synthétiques Deriv.

Ce script :
1. Se connecte à l'API WebSocket Deriv.
2. Récupère la liste des indices synthétiques publics.
3. Pour chaque symbole, télécharge l'historique et lance les stratégies.
4. Affiche un tableau comparatif et exporte un CSV de résultats.

Usage :
    python run_all.py                 # scan complet par défaut
    python run_all.py --granularity 300
    python run_all.py --strategy rsi_reversion
    python run_all.py --symbols R_75,R_50,R_25   # sous-ensemble
    python run_all.py --list-only     # affiche les symboles sans backtester
"""

from __future__ import annotations

import argparse
import asyncio
import sys

import pandas as pd

from quant.backtest import Backtest
from quant.deriv import DerivClient, DerivError, DERIV_URL
from quant.strategy import MACrossoverStrategy, RSIReversionStrategy


def build_strategies(data: pd.DataFrame, name: str):
    """Construit les stratégies à tester sur un jeu de données."""
    if name == "rsi_reversion":
        return [("RSI réversion (14/30/50)",
                 RSIReversionStrategy(data, 14, 30.0, 50.0))]
    if name == "croisement_ma":
        return [("Croisement MA (20/50)",
                 MACrossoverStrategy(data, 20, 50))]
    # par défaut : les deux
    return [
        ("Croisement MA (20/50)", MACrossoverStrategy(data, 20, 50)),
        ("RSI réversion (14/30/50)", RSIReversionStrategy(data, 14, 30.0, 50.0)),
    ]


def run_backtest(data: pd.DataFrame, strategy, name: str,
                 commission: float, slippage: float) -> dict:
    bt = Backtest(strategy, data, initial_capital=10_000.0,
                  commission=commission, slippage=slippage)
    curve, trades = bt.run()
    stats = bt.performance()
    return {
        "strategy": name,
        "n_trades": stats["n_trades"],
        "win_rate": stats["win_rate"],
        "cagr": stats["cagr"],
        "sharpe": stats["sharpe"],
        "sortino": stats["sortino"],
        "max_drawdown": stats["max_drawdown"],
        "total_return": stats["total_return"],
        "profit_factor": stats.get("profit_factor", float("nan")),
    }


async def scan_one(client: DerivClient, symbol: str, df_symbols: pd.DataFrame,
                   granularity: int, count: int,
                   strategy_names: list[str],
                   commission: float, slippage: float) -> list[dict]:
    """Télécharge un symbole et lance les stratégies dessus."""
    if not df_symbols.empty:
        match = df_symbols[df_symbols["symbol"] == symbol]
        display = match["display_name"].iloc[0] if len(match) else symbol
    else:
        display = symbol

    try:
        data = await client.get_ohlcv(symbol, count=count,
                                      granularity=granularity)
    except DerivError as e:
        print(f"  ✗ {symbol:12s} échec téléchargement : {e}")
        return []
    except KeyError:
        print(f"  ✗ {symbol:12s} échec téléchargement (champ inattendu)")
        return []

    if len(data) < 200:
        print(f"  ✗ {symbol:12s} trop de barres ({len(data)})")
        return []

    results = []
    for name in strategy_names:
        for sname, strategy in build_strategies(data, name):
            try:
                res = run_backtest(data, strategy, sname,
                                   commission=commission, slippage=slippage)
                res["symbol"] = symbol
                res["display"] = display
                res["n_bars"] = len(data)
                res["first_date"] = data.index[0].date()
                res["last_date"] = data.index[-1].date()
                results.append(res)
            except Exception as e:  # noqa: BLE001
                print(f"  ✗ {symbol:12s} backtest {sname} échoué : {e}")
    if results:
        print(f"  ✓ {symbol:12s} ({display[:28]:28s}) "
              f"{len(data)} barres -> {len(results)} résultats")
    return results


async def scan_all(symbols: list[str], df_symbols: pd.DataFrame,
                   granularity: int, count: int,
                   strategy_names: list[str],
                   commission: float, slippage: float) -> pd.DataFrame:
    client = DerivClient()
    try:
        await client.connect()
        print(f"✓ Connecté à {DERIV_URL}")

        rows: list[dict] = []
        for sym in symbols:
            rows.extend(await scan_one(
                client, sym, df_symbols, granularity, count,
                strategy_names, commission, slippage))
        return pd.DataFrame(rows)
    finally:
        await client.close()


async def list_symbols_only() -> None:
    client = DerivClient()
    try:
        await client.connect()
        ok = await client.verify_connection()
        print(f"Connecté : {ok}")
        syms = await client.active_symbols()
        print(f"{len(syms)} symboles disponibles.")
        df = client.filter_synthetic(syms)
        if df.empty:
            print("Aucun symbole synthétique trouvé.")
            return
        print(df[["symbol", "display_name"]].to_string(index=False))
    except DerivError as e:
        print(f"[DERIV ERREUR] {e}")
    finally:
        await client.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Scan des indices Deriv.")
    parser.add_argument("--granularity", "-g", type=int, default=3600,
                        help="Granularité des bougies (60, 300, 3600, ...). "
                             "Défaut: 3600 (= 1h).")
    parser.add_argument("--count", "-c", type=int, default=5000,
                        help="Nombre de bougies à télécharger par symbole.")
    parser.add_argument("--strategy", "-s", default="auto",
                        choices=["auto", "croisement_ma", "rsi_reversion"],
                        help="Stratégie(s) à tester (défaut: auto = les deux).")
    parser.add_argument("--symbols", type=str, default=None,
                        help="Liste de symboles séparés par des virgules "
                             "(défaut: tous les indices synthétiques).")
    parser.add_argument("--commission", type=float, default=0.001,
                        help="Commission proportionnelle (10 bp par défaut).")
    parser.add_argument("--slippage", type=float, default=0.0005,
                        help="Slippage en fraction (5 bp par défaut).")
    parser.add_argument("--max-symbols", type=int, default=0,
                        help="Limit le nombre de symboles testés (pour démo).")
    parser.add_argument("--list-only", action="store_true",
                        help="Affiche les symboles sans backtester.")
    args = parser.parse_args()

    if args.list_only:
        asyncio.run(list_symbols_only())
        return

    strat_names = ["croisement_ma", "rsi_reversion"] if args.strategy == "auto" \
        else [args.strategy]

    df_syms = asyncio.run(fetch_symbols())

    if args.symbols:
        symbols = [s.strip().upper() for s in args.symbols.split(",")]
    else:
        symbols = df_syms["symbol"].tolist() if not df_syms.empty else []
    if args.max_symbols:
        symbols = symbols[: args.max_symbols]

    print(f"Symboles à tester ({len(symbols)}) : {', '.join(symbols[:8])}"
          f"{'…' if len(symbols) > 8 else ''}")
    print(f"Granularité : {args.granularity}s | Bougies : {args.count}\n")

    results = asyncio.run(scan_all(
        symbols, df_syms, args.granularity, args.count,
        strat_names, args.commission, args.slippage))

    if results.empty:
        print("Aucun résultat.")
        return

    # Tri par meilleure Sharpe (discutable, mais instructif)
    results = results.sort_values("sharpe", ascending=False)

    print("\n" + "═" * 110)
    print(f"{'Symbol':<12} {'Stratégie':<24} {'CAGR':>8} {'Sharpe':>7} "
          f"{'Sortino':>7} {'MaxDD':>8} {'Win%':>7} {'PF':>6} {'Trades':>6}")
    print("═" * 110)
    for _, row in results.iterrows():
        print(f"{row['symbol']:<12} {row['strategy']:<24} "
              f"{row['cagr']:>8.1%} {row['sharpe']:>7.2f} "
              f"{row['sortino']:>7.2f} {row['max_drawdown']:>8.1%} "
              f"{row['win_rate']:>7.1%} {row['profit_factor']:>6.2f} "
              f"{int(row['n_trades']):>6}")
    print("═" * 110)

    out = f"scan_results_g{args.granularity}.csv"
    results.to_csv(out, index=False)
    print(f"\nRésultats exportés dans {out}")


async def fetch_symbols() -> pd.DataFrame:
    client = DerivClient()
    try:
        await client.connect()
        syms = await client.active_symbols()
        return client.filter_synthetic(syms)
    except DerivError as e:
        print(f"[DERIV ERREUR] {e}")
        print("[INFO] Impossible de lister les symboles - réessayez plus tard.")
        return pd.DataFrame()
    finally:
        await client.close()


if __name__ == "__main__":
    main()
