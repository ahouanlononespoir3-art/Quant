import unittest

import pandas as pd

from quant.backtest import Backtest
from quant.strategy import RSIReversionStrategy, Strategy


class FixedSignalStrategy(Strategy):
    def __init__(self, data, risk_profile="rsi"):
        super().__init__(data)
        self.risk_profile = risk_profile

    def next_signal(self):
        return 1 if self.i >= 15 else 0


def make_data(changes=None):
    rows = [{"open": 100.0, "high": 102.0, "low": 98.0, "close": 100.0}
            for _ in range(20)]
    for index, values in (changes or {}).items():
        rows[index].update(values)
    return pd.DataFrame(rows, index=pd.date_range("2025-01-01", periods=20))


class BacktestRiskTests(unittest.TestCase):
    def run_fixed_strategy(self, data, risk_profile="rsi"):
        strategy = FixedSignalStrategy(data, risk_profile)
        backtest = Backtest(strategy, data, commission=0)
        backtest.run()
        return backtest

    def test_rsi_stop_loss_closes_trade_and_records_levels(self):
        data = make_data({16: {"low": 93.9}})
        backtest = self.run_fixed_strategy(data)

        self.assertEqual(len(backtest.trade_log.trades), 1)
        trade = backtest.trade_log.trades[0]
        self.assertAlmostEqual(trade.stop_loss, 94.05)
        self.assertAlmostEqual(trade.take_profit, 112.05)
        self.assertEqual(trade.exit_reason, "Stop Loss")
        self.assertAlmostEqual(trade.exit_price, trade.stop_loss * (1 - 0.0005))

    def test_take_profit_closes_trade(self):
        data = make_data({16: {"high": 112.1}})
        backtest = self.run_fixed_strategy(data)

        trade = backtest.trade_log.trades[0]
        self.assertEqual(trade.exit_reason, "Take Profit")
        self.assertAlmostEqual(trade.exit_price, trade.take_profit * (1 - 0.0005))

    def test_trailing_stop_only_moves_in_favorable_direction(self):
        data = make_data({
            16: {"open": 106.0, "high": 108.0, "low": 106.0, "close": 107.0},
            17: {"open": 104.0, "high": 105.0, "low": 102.5, "close": 104.0},
        })
        backtest = self.run_fixed_strategy(data)

        trade = backtest.trade_log.trades[0]
        self.assertEqual(trade.exit_reason, "Stop Loss")
        self.assertGreater(trade.final_stop_loss, trade.stop_loss)
        self.assertGreaterEqual(trade.final_stop_loss, trade.stop_loss)

    def test_combined_strategy_skips_trade_without_swing_obstacles(self):
        backtest = self.run_fixed_strategy(make_data(), "combined")

        self.assertEqual(len(backtest.trade_log.trades), 0)

    def test_combined_strategy_uses_confirmed_obstacles_when_risk_is_valid(self):
        data = make_data({7: {"low": 90.0}, 10: {"high": 125.0}})
        backtest = Backtest(FixedSignalStrategy(data, "combined"), data)

        levels = backtest._signal_levels(15, 1, 100.0)

        self.assertIsNotNone(levels)
        self.assertLess(levels[0], 90.0)
        self.assertEqual(levels[1], 125.0)

    def test_ma_and_rsi_profiles_use_distinct_atr_stop_distances(self):
        data = make_data()
        rsi = Backtest(FixedSignalStrategy(data, "rsi"), data)
        ma = Backtest(FixedSignalStrategy(data, "ma"), data)

        rsi_levels = rsi._signal_levels(15, 1, 100.0)
        ma_levels = ma._signal_levels(15, 1, 100.0)
        self.assertAlmostEqual(rsi_levels[0], 94.0)
        self.assertAlmostEqual(ma_levels[0], 92.0)
        self.assertAlmostEqual(rsi_levels[1], 112.0)
        self.assertAlmostEqual(ma_levels[1], 112.0)

    def test_rsi_signal_holds_until_its_exit_threshold(self):
        data = make_data()
        strategy = RSIReversionStrategy(data)
        strategy.rsi = pd.Series([20.0, 40.0, 55.0] + [50.0] * 17)

        strategy.i = 0
        self.assertEqual(strategy.next_signal(), 1)
        strategy.on_trade(1, 100.0)
        strategy.i = 1
        self.assertEqual(strategy.next_signal(), 1)
        strategy.i = 2
        self.assertEqual(strategy.next_signal(), 0)


if __name__ == "__main__":
    unittest.main()
