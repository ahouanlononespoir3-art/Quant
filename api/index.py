"""api/index.py — Serverless API Vercel (Flask WSGI).

Routes :
    GET  /api/health
    GET  /api/config
    GET  /api/backtest   ?symbol=R_75&strategy=rsi_reversion&granularity=3600&count=1500
    GET  /api/symbols
    GET  /api/ohlcv      ?symbol=R_75&granularity=3600&count=1500
    POST /api/scan       {"symbols": [...], "strategy": "...", ...}

Déployé comme fonction Vercel ; le frontend statique les appelle via API_BASE.
"""

from __future__ import annotations

import asyncio
import os
import sys
from datetime import datetime

# ── rendre le paquet `quant` importable depuis la racine du repo ─────────────
_HERE = os.path.dirname(os.path.abspath(__file__))          # …/Quant/api
for _p in (_HERE, os.path.dirname(_HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from flask import Flask, jsonify, request, Response  # noqa: E402
from flask_cors import CORS  # noqa: E402

app = Flask(__name__)
CORS(app, resources={r"/api/*": {"origins": "*"}})


# ══════════════════════════════════════════════════════════════════════════════
# Helpers asyncio
# ══════════════════════════════════════════════════════════════════════════════

def _run(coro):
    """Exécute une coroutine (loop neuf si aucun ne tourne)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
        return ex.submit(asyncio.run, coro).result(timeout=55)


def _fetch(symbol: str, count: int, granularity: int):
    from quant.deriv import DerivClient
    async def _c():
        client = DerivClient()
        try:
            await client.connect()
            return await client.get_ohlcv(symbol, count=count,
                                          granularity=granularity)
        finally:
            await client.close()
    return _run(_c())


def _list_symbols():
    from quant.deriv import DerivClient
    async def _c():
        client = DerivClient()
        try:
            await client.connect()
            syms = await client.active_symbols()
            return client.filter_synthetic(syms)
        finally:
            await client.close()
    return _run(_c())


# ══════════════════════════════════════════════════════════════════════════════
# Routes
# ══════════════════════════════════════════════════════════════════════════════

@app.route("/api/health")
def health():
    return jsonify({"status": "ok", "ts": datetime.utcnow().isoformat()})


@app.route("/api/config")
def config():
    return jsonify({
        "strategies": {
            "croisement_ma": {
                "label": "MA Crossover",
                "description": "Croisement de moyennes mobiles (trend-following)",
                "params": {
                    "short_window": {"type": "int", "default": 20},
                    "long_window":  {"type": "int", "default": 50},
                },
            },
            "rsi_reversion": {
                "label": "RSI Réversion",
                "description": "Réversion RSI de Wilder (survente/surachat)",
                "params": {
                    "rsi_period": {"type": "int", "default": 14},
                    "oversold":   {"type": "float", "default": 30.0},
                    "overbought": {"type": "float", "default": 70.0},
                    "exit_level": {"type": "float", "default": 50.0},
                },
            },
            "rsi_ma": {
                "label": "Confluence RSI + MA",
                "description": "Signaux RSI confirmés par un croisement de moyennes mobiles",
                "params": {
                    "rsi_period": {"type": "int", "default": 14},
                    "oversold": {"type": "float", "default": 30.0},
                    "overbought": {"type": "float", "default": 70.0},
                    "short_window": {"type": "int", "default": 20},
                    "long_window": {"type": "int", "default": 50},
                },
            },
        },
        "granularities": {
            "60": "1 min", "300": "5 min", "900": "15 min",
            "1800": "30 min", "3600": "1 heure",
            "14400": "4 heures", "86400": "1 jour",
        },
        "websocket_url": "wss://api.derivws.com/trading/v1/options/ws/public",
        "symbol_families": {
            "Volatility":  ["R_10", "R_25", "R_50", "R_75", "R_100",
                            "1HZ10V", "1HZ15V", "1HZ25V", "1HZ30V",
                            "1HZ50V", "1HZ75V", "1HZ90V", "1HZ100V",
                            "RB100", "RB200"],
            "Step Index":  ["stpRNG", "stpRNG2", "stpRNG3", "stpRNG4", "stpRNG5"],
            "Jump":        ["JD10", "JD25", "JD50", "JD75", "JD100"],
            "Crash/Boom":  ["CRASH50", "CRASH99", "CRASH100", "CRASH150N",
                            "CRASH200", "CRASH300N", "CRASH500", "CRASH600",
                            "CRASH900", "CRASH1000", "BOOM50", "BOOM99",
                            "BOOM100", "BOOM150N", "BOOM200", "BOOM300N",
                            "BOOM500", "BOOM600", "BOOM900", "BOOM1000"],
            "Daily":       ["RDBEAR", "RDBULL"],
        },
    })


@app.route("/api/backtest")
def backtest():
    from quant.backtest import Backtest
    from quant.strategy import (
        MACrossoverStrategy,
        RSIReversionStrategy,
        RSIMACrossoverStrategy,
    )

    symbol      = request.args.get("symbol", "R_75").upper()
    strategy_n  = request.args.get("strategy", "rsi_reversion")
    try:
        granularity = int(request.args.get("granularity", 3600))
        count       = min(5000, max(100, int(request.args.get("count", 1500))))
    except ValueError:
        granularity, count = 3600, 1500

    p = {}
    for key, fn in (("short_window", int), ("long_window", int),
                    ("rsi_period", int), ("oversold", float),
                    ("overbought", float), ("exit_level", float)):
        val = request.args.get(key)
        if val is not None:
            try: p[key] = fn(val)
            except (ValueError, TypeError): pass

    try:
        data = _fetch(symbol, count, granularity)
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": f"Erreur Deriv : {exc}", "symbol": symbol}), 502

    if data is None or len(data) < 50:
        return jsonify({"error": f"Pas assez de données pour {symbol}"}), 404

    if strategy_n == "croisement_ma":
        strat = MACrossoverStrategy(data, p.get("short_window", 20),
                                    p.get("long_window", 50))
    elif strategy_n == "rsi_ma":
        strat = RSIMACrossoverStrategy(
            data,
            rsi_period=p.get("rsi_period", 14),
            oversold=p.get("oversold", 30.0),
            overbought=p.get("overbought", 70.0),
            short_window=p.get("short_window", 20),
            long_window=p.get("long_window", 50),
        )
    else:
        strat = RSIReversionStrategy(
            data,
            period=p.get("rsi_period", 14),
            oversold=p.get("oversold", 30.0),
            exit_level=p.get("exit_level", 50.0),
            overbought=p.get("overbought", 70.0),
        )

    bt = Backtest(strat, data, initial_capital=10_000.0,
                  commission=0.001, slippage=0.0005)
    curve, trades = bt.run()
    stats = bt.performance()

    td = trades.to_dataframe()
    trades_rows = []
    if not td.empty:
        cols = [c for c in ("direction", "entry_date", "exit_date",
                            "entry_price", "exit_price", "pnl", "pnl_pct",
                            "stop_loss", "take_profit", "final_stop_loss",
                            "exit_reason", "holding_days") if c in td.columns]
        trades_rows = td[cols].tail(15).to_dict(orient="records")
        for r in trades_rows:
            for k in ("entry_date", "exit_date"):
                if k in r and hasattr(r[k], "strftime"):
                    r[k] = str(r[k])

    def _r(v):
        return round(float(v), 6) if isinstance(v, float) else v

    return jsonify({
        "symbol": symbol,
        "strategy": strategy_n,
        "n_bars": len(data),
        "first_date": str(data.index[0].date()),
        "last_date":  str(data.index[-1].date()),
        "metrics": {k: _r(v) for k, v in stats.items()},
        "equity": [{"date": str(d.date()), "value": round(float(x), 2)}
                   for d, x in curve.items()],
        "trades": trades_rows,
    })


@app.route("/api/symbols")
def symbols():
    try:
        df = _list_symbols()
        rows = [{"symbol": r.symbol, "display_name": r.display_name,
                 "market": r.market, "submarket": r.submarket}
                for r in df.itertuples()]
        return jsonify({"symbols": rows, "count": len(rows)})
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": str(exc), "symbols": []}), 503


@app.route("/api/ohlcv")
def ohlcv():
    symbol = request.args.get("symbol", "R_75").upper()
    try:
        granularity = int(request.args.get("granularity", 3600))
        count = min(5000, int(request.args.get("count", 1500)))
    except ValueError:
        granularity, count = 3600, 1500
    try:
        data = _fetch(symbol, count, granularity)
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": str(exc)}), 502
    rows = [{"datetime": d.isoformat(),
             "open": float(r["open"]), "high": float(r["high"]),
             "low": float(r["low"]), "close": float(r["close"]),
             "volume": float(r["volume"])}
            for d, r in data.iterrows()]
    return jsonify({"symbol": symbol, "n": len(rows), "candles": rows})


@app.route("/api/scan", methods=["POST", "OPTIONS"])
def scan():
    if request.method == "OPTIONS":
        return Response(status=204)
    from quant.backtest import Backtest
    from quant.strategy import (
        MACrossoverStrategy,
        RSIReversionStrategy,
        RSIMACrossoverStrategy,
    )

    body = request.get_json(silent=True) or {}
    symbols = (body.get("symbols") or ["R_75"])[:20]
    strategy_n = body.get("strategy", "rsi_reversion")
    try:
        granularity = int(body.get("granularity", 3600))
        count = min(5000, max(100, int(body.get("count", 1500))))
    except (ValueError, TypeError):
        granularity, count = 3600, 1500

    results = []
    for sym in symbols:
        sym = str(sym).upper()
        try:
            data = _fetch(sym, count, granularity)
        except Exception:  # noqa: BLE001
            continue
        if data is None or len(data) < 200:
            continue
        if strategy_n == "croisement_ma":
            strat = MACrossoverStrategy(data, 20, 50)
        elif strategy_n == "rsi_ma":
            strat = RSIMACrossoverStrategy(data, 14, 30.0, 70.0, 20, 50)
        else:
            strat = RSIReversionStrategy(data, 14, 30.0, 50.0, 70.0)
        bt = Backtest(strat, data, initial_capital=10_000.0,
                      commission=0.001, slippage=0.0005)
        bt.run()
        st = bt.performance()
        pf = st.get("profit_factor", 0)
        if pf == float("inf") or pf > 9999:
            pf = None
        results.append({
            "symbol": sym, "n_bars": len(data),
            "cagr":     round(st.get("cagr", 0), 4),
            "sharpe":   round(st.get("sharpe", 0), 4),
            "sortino":  round(st.get("sortino", 0), 4),
            "max_dd":   round(st.get("max_drawdown", 0), 4),
            "win_rate": round(st.get("win_rate", 0), 4),
            "n_trades": st.get("n_trades", 0),
            "pf":       round(pf, 2) if pf is not None else None,
        })

    results.sort(key=lambda x: x["sharpe"], reverse=True)
    return jsonify({"results": results, "total": len(results)})


# Vercel attend un WSGI callable nommé `app` (Flask) — rien d'autre à faire.
