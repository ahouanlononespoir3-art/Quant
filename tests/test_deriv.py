import json
import unittest

from quant.deriv import DerivClient


class FakeWebSocket:
    def __init__(self, response):
        self.response = response
        self.sent = []

    async def send(self, raw):
        self.sent.append(json.loads(raw))

    async def recv(self):
        return json.dumps({
            "req_id": self.sent[-1]["req_id"],
            **self.response,
        })


class DerivClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_get_ohlcv_uses_ticks_history_candles(self):
        websocket = FakeWebSocket({
            "candles": [{
                "epoch": 1_700_000_000,
                "open": 10.0,
                "high": 12.0,
                "low": 9.0,
                "close": 11.0,
            }]
        })
        client = DerivClient()
        client.ws = websocket

        data = await client.get_ohlcv("R_75", count=100, granularity=60)

        self.assertEqual(websocket.sent[0]["ticks_history"], "R_75")
        self.assertEqual(websocket.sent[0]["style"], "candles")
        self.assertEqual(websocket.sent[0]["granularity"], 60)
        self.assertEqual(len(data), 1)
        self.assertEqual(data.iloc[0]["close"], 11.0)
        self.assertEqual(data.iloc[0]["volume"], 0.0)

    async def test_active_symbols_uses_current_symbol_fields(self):
        websocket = FakeWebSocket({
            "active_symbols": [{
                "underlying_symbol": "R_75",
                "underlying_symbol_name": "Volatility 75 Index",
                "market": "synthetic_index",
                "submarket": "random_index",
            }]
        })
        client = DerivClient()
        client.ws = websocket

        symbols = await client.active_symbols()
        filtered = client.filter_synthetic(symbols)

        self.assertNotIn("product_type", websocket.sent[0])
        self.assertEqual(filtered.iloc[0]["symbol"], "R_75")
        self.assertEqual(filtered.iloc[0]["display_name"], "Volatility 75 Index")

    def test_filter_synthetic_excludes_baskets_but_keeps_daily_indices(self):
        client = DerivClient()
        symbols = [
            {
                "symbol": "RDBEAR",
                "display_name": "Bear Market Index",
                "market": "synthetic_index",
                "submarket": "random_daily",
            },
            {
                "symbol": "WLDAUD",
                "display_name": "AUD Basket",
                "market": "synthetic_index",
                "submarket": "forex_basket",
            },
            {
                "symbol": "WLDXAU",
                "display_name": "Gold Basket",
                "market": "synthetic_index",
                "submarket": "commodity_basket",
            },
        ]

        filtered = client.filter_synthetic(symbols)

        self.assertEqual(filtered["symbol"].tolist(), ["RDBEAR"])


if __name__ == "__main__":
    unittest.main()
