"""API Vercel : backtest d'une stratégie sur un symbole Deriv, à la demande.

Query params :
    symbol      : ex R_75, R_50, JD10, CRASH1000 (défaut R_75)
    granularity : 60, 300, 900, 3600... (défaut 3600)
    count       : nombre de bougies, max 5000 (défaut 2000)
    strategy    : croisement_ma | rsi_reversion | rsi_ma (défaut rsi_reversion)
"""

import json
import os
import sys

# ---- import du paquet quant : monkeypatch path pour serverless ----
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from http.server import BaseHTTPRequestHandler  # noqa: E402

import pandas as pd  # noqa: E402

from quant.backtest import Backtest  # noqa: E402
from quant.deriv import DerivClient, DerivError  # noqa: E402
from quant.strategy import (MACrossoverStrategy,  # noqa: E402
                            RSIReversionStrategy, RSIMACrossoverStrategy)


def build_strategy(data, name: str, params: dict):
    if name == "croisement_ma":
        return MACrossoverStrategy(data,
                                   params.get("short_window", 20),
                                   params.get("long_window", 50))
    if name == "rsi_ma":
        return RSIMACrossoverStrategy(
            data,
            rsi_period=params.get("rsi_period", 14),
            oversold=params.get("oversold", 30.0),
            overbought=params.get("overbought", 70.0),
            short_window=params.get("short_window", 20),
            long_window=params.get("long_window", 50),
        )
    return RSIReversionStrategy(data,
                                period=params.get("rsi_period", 14),
                                oversold=params.get("oversold", 30.0),
                                exit_level=params.get("exit_level", 50.0),
                                overbought=params.get("overbought", 70.0))


def run_backtest(symbol: str, granularity: int, count: int,
                 strategy_name: str, params: dict) -> dict:
    import asyncio

    async def _fetch():
        client = DerivClient()
        try:
            await client.connect()
            data = await client.get_ohlcv(symbol, count=count,
                                          granularity=granularity)
            return data
        finally:
            await client.close()

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        data = loop.run_until_complete(_fetch())
    finally:
        loop.close()

    if len(data) < 200:
        return {"error": f"Pas assez de données pour {symbol} ({len(data)} barres)"}

    strategy = build_strategy(data, strategy_name, params)
    bt = Backtest(strategy, data, initial_capital=10_000.0,
                  commission=params.get("commission", 0.001),
                  slippage=params.get("slippage", 0.0005))
    curve, trades = bt.run()
    stats = bt.performance()

    return {
        "symbol": symbol,
        "strategy": strategy_name,
        "n_bars": len(data),
        "first_date": str(data.index[0].date()),
        "last_date": str(data.index[-1].date()),
        "metrics": stats,
        "equity": [
            {"date": str(d.date()), "value": round(float(v), 2)}
            for d, v in curve.items()
        ],
    }


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        from urllib.parse import urlparse, parse_qs

        q = parse_qs(urlparse(self.path).query)
        symbol = q.get("symbol", ["R_75"])[0]
        try:
            granularity = int(q.get("granularity", ["3600"])[0])
        except ValueError:
            granularity = 3600
        try:
            count = min(5000, int(q.get("count", ["2000"])[0]))
        except ValueError:
            count = 2000
        strategy_name = q.get("strategy", ["rsi_reversion"])[0]

        params = {}
        for k in ("short_window", "long_window", "rsi_period", "oversold",
                  "overbought", "exit_level", "commission", "slippage"):
            if k in q:
                try:
                    params[k] = float(q[k][0])
                except ValueError:
                    pass

        try:
            result = run_backtest(symbol.upper(), granularity, count,
                                  strategy_name, params)
        except DerivError as exc:
            result = {"error": f"Erreur Deriv : {exc}"}
        except Exception as exc:  # noqa: BLE001
            result = {"error": f"Erreur interne : {exc}"}

        payload = json.dumps(result).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(payload)
