"""Indicateurs techniques réutilisables (vectorisés, pandas)."""

from __future__ import annotations
import numpy as np
import pandas as pd


def sma(series: pd.Series, window: int) -> pd.Series:
    """Moyenne mobile simple."""
    return series.rolling(window).mean()


def ema(series: pd.Series, span: int) -> pd.Series:
    """Moyenne mobile exponentielle."""
    return series.ewm(span=span, adjust=False).mean()


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    """RSI de Wilder.

    Args:
        close: Prix de clôture.
        period: Période de rétrospective (défaut 14).

    Returns:
        Série du RSI (NaN sur les `period` premières barres).
    """
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = (-delta).clip(lower=0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    return 100 - (100 / (1 + rs))


def macd(close: pd.Series, fast: int = 12, slow: int = 26,
         signal: int = 9) -> pd.DataFrame:
    """MACD (série + ligne de signal + histogramme).

    Returns:
        DataFrame avec colonnes 'macd', 'signal', 'hist'.
    """
    macd_line = ema(close, fast) - ema(close, slow)
    signal_line = macd_line.ewm(span=signal, adjust=False).mean()
    return pd.DataFrame(
        {"macd": macd_line, "signal": signal_line,
         "hist": macd_line - signal_line})


def bollinger(close: pd.Series, window: int = 20, k: float = 2.0
              ) -> pd.DataFrame:
    """Bandes de Bollinger.

    Returns:
        DataFrame avec colonnes 'mid', 'upper', 'lower', 'band_width'.
    """
    mid = sma(close, window)
    std = close.rolling(window).std()
    upper = mid + k * std
    lower = mid - k * std
    return pd.DataFrame(
        {"mid": mid, "upper": upper, "lower": lower,
         "band_width": (upper - lower) / mid.replace(0, np.nan)})


def atr(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14
        ) -> pd.Series:
    """Average True Range (volatilité)."""
    prev_close = close.shift(1)
    tr = pd.concat(
        [high - low,
         (high - prev_close).abs(),
         (low - prev_close).abs()],
        axis=1).max(axis=1)
    return tr.ewm(alpha=1 / period, adjust=False).mean()


def volatility(close: pd.Series, window: int = 20,
               periods_per_year: int = 252) -> pd.Series:
    """Volatilité historique annualisée."""
    ret = close.pct_change()
    return ret.rolling(window).std() * np.sqrt(periods_per_year)
