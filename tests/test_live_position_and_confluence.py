import unittest
from dataclasses import fields
from unittest.mock import patch

import numpy as np
import pandas as pd

from api.index import app
from api.backtest import build_strategy
from quant.live_engine import Position
from quant.strategy import RSIMACrossoverStrategy, RSIReversionStrategy


class PositionSchemaTests(unittest.TestCase):
    def test_positions_have_no_stop_or_target_fields(self):
        names = {field.name for field in fields(Position)}

        self.assertNotIn("stop_loss", names)
        self.assertNotIn("take_profit", names)


class StrategyTests(unittest.TestCase):
    def test_rsi_reversion_shorts_overbought_and_exits_at_level(self):
        strategy = RSIReversionStrategy(
            pd.DataFrame({"close": [10.0, 11.0, 12.0]}),
            period=2,
            exit_level=50.0,
            overbought=70.0,
        )
        strategy.rsi = pd.Series([50.0, 80.0, 40.0])

        strategy.i = 1
        self.assertEqual(strategy.next_signal(), -1)
        strategy.on_trade(-1, 12.0)

        strategy.i = 2
        self.assertEqual(strategy.next_signal(), 0)

    def test_rsi_ma_opens_only_when_indicators_confirm_same_direction(self):
        strategy = RSIMACrossoverStrategy(
            pd.DataFrame({"close": [10.0, 11.0, 12.0]}),
            rsi_period=2,
            short_window=2,
            long_window=3,
        )
        strategy.rsi = pd.Series([35.0, 25.0, 25.0])
        strategy.short_ma = pd.Series([1.0, 2.0, 2.0])
        strategy.long_ma = pd.Series([2.0, 1.0, 1.0])
        strategy.i = 1

        self.assertEqual(strategy.next_signal(), 1)

        strategy.short_ma = pd.Series([3.0, 1.0, 1.0])
        strategy.long_ma = pd.Series([2.0, 2.0, 2.0])
        self.assertEqual(strategy.next_signal(), 0)


class DeployedApiTests(unittest.TestCase):
    def test_config_exposes_confluence_strategy(self):
        response = app.test_client().get("/api/config")

        self.assertEqual(response.status_code, 200)
        self.assertIn("rsi_ma", response.get_json()["strategies"])

    def test_standalone_backtest_factory_builds_confluence_strategy(self):
        data = pd.DataFrame({"close": [10.0, 11.0, 12.0]})

        strategy = build_strategy(data, "rsi_ma", {})

        self.assertIsInstance(strategy, RSIMACrossoverStrategy)

    def test_backtest_route_uses_confluence_strategy(self):
        count = 220
        close = 100 + np.sin(np.arange(count) / 5) + np.arange(count) * 0.01
        data = pd.DataFrame(
            {"close": close},
            index=pd.date_range("2025-01-01", periods=count, freq="h"),
        )
        with patch("api.index._fetch", return_value=data), patch(
            "quant.strategy.RSIMACrossoverStrategy",
            wraps=RSIMACrossoverStrategy,
        ) as strategy_factory:
            response = app.test_client().get(
                "/api/backtest?symbol=R_75&strategy=rsi_ma&count=220"
            )

        self.assertEqual(response.status_code, 200)
        strategy_factory.assert_called_once()


if __name__ == "__main__":
    unittest.main()
