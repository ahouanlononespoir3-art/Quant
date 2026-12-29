"""Quant - moteur de trading quantitatif."""

from quant.data import generate_ohlcv, load_csv
from quant.deriv import DerivClient, DerivError, fetch_ohlcv
from quant.indicators import sma, ema, rsi, macd, bollinger, atr, volatility
from quant.live_engine import LiveEngine, SignalEvent, Position, TickBuffer
from quant.metrics import (cagr, max_drawdown, sharpe_ratio, sortino_ratio,
                            summary_stats, win_rate)
from quant.strategy import (MACrossoverStrategy, RSIReversionStrategy,
                            RSIMACrossoverStrategy, Strategy)
from quant.backtest import Backtest, Trade, TradeLog

__all__ = [
    # Data
    "generate_ohlcv", "load_csv",
    # Deriv
    "DerivClient", "DerivError", "fetch_ohlcv",
    # Indicators
    "sma", "ema", "rsi", "macd", "bollinger", "atr", "volatility",
    # Live engine
    "LiveEngine", "SignalEvent", "Position", "TickBuffer",
    # Metrics
    "cagr", "max_drawdown", "sharpe_ratio", "sortino_ratio",
    "summary_stats", "win_rate",
    # Strategy
    "Strategy", "MACrossoverStrategy", "RSIReversionStrategy",
    "RSIMACrossoverStrategy",
    # Backtest
    "Backtest", "Trade", "TradeLog",
]

__version__ = "1.0.0"
