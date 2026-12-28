"""Métriques de performance pour l'évaluation des stratégies de trading."""

import numpy as np
import pandas as pd


def cagr(returns: pd.Series, periods_per_year: int = 252) -> float:
    """Annualized compound growth rate.

    Args:
        returns: Daily (or per-period) returns series.
        periods_per_year: Number of periods in a year (252 for daily).

    Returns:
        Annualized CAGR as a float.
    """
    gross = (1 + returns).cumprod()
    n_periods = len(returns)
    years = n_periods / periods_per_year
    if years == 0:
        return 0.0
    return float(gross.iloc[-1] ** (1 / years) - 1.0)


def max_drawdown(equity_curve: pd.Series) -> float:
    """Maximum drawdown from peak to trough.

    Args:
        equity_curve: Portfolio equity curve (cumulative returns).

    Returns:
        Maximum drawdown as a float between -1 and 0.
    """
    roll_max = equity_curve.cummax()
    drawdown = (equity_curve - roll_max) / roll_max
    return float(drawdown.min())


def sharpe_ratio(returns: pd.Series, periods_per_year: int = 252,
                 risk_free_rate: float = 0.0) -> float:
    """Annualized Sharpe ratio.

    Args:
        returns: Daily (or per-period) excess returns.
        periods_per_year: Number of periods in a year.
        risk_free_rate: Annualized risk-free rate (used only for doc;
                       daily rf is subtracted from returns here).

    Returns:
        Annualized Sharpe ratio.
    """
    excess = returns - risk_free_rate / periods_per_year
    if excess.std() == 0:
        return 0.0
    return float(np.sqrt(periods_per_year) * excess.mean() / excess.std())


def sortino_ratio(returns: pd.Series, periods_per_year: int = 252,
                  target_return: float = 0.0) -> float:
    """Annualized Sortino ratio.

    Args:
        returns: Daily (or per-period) returns.
        periods_per_year: Number of periods in a year.
        target_return: Target (or minimum acceptable) return per period.

    Returns:
        Annualized Sortino ratio.
    """
    excess = returns - target_return
    downside = excess[excess < 0]
    if len(downside) == 0 or downside.std() == 0:
        return float("inf") if excess.mean() > 0 else 0.0
    return float(np.sqrt(periods_per_year) * excess.mean() / downside.std())


def win_rate(trades: pd.DataFrame) -> float:
    """Fraction of winning trades.

    Args:
        trades: DataFrame with a 'pnl' column (positive = win).

    Returns:
        Win rate as float in [0, 1].
    """
    if "pnl" not in trades.columns or trades["pnl"].size == 0:
        return 0.0
    return float((trades["pnl"] > 0).mean())


def summary_stats(equity_curve: pd.Series, trades: pd.DataFrame | None = None,
                  returns: pd.Series | None = None) -> dict:
    """Return a dict of key performance metrics.

    Args:
        equity_curve: Cumulative portfolio equity.
        trades: Optional DataFrame with 'pnl' column.
        returns: Optional daily returns series (used if equity_curve not
                 excess‑return adjusted).

    Returns:
        Dict with CAGR, annualized Sharpe, max drawdown, win rate, final value.
    """
    daily_ret = equity_curve.pct_change().dropna()
    stats = {
        "cagr": cagr(daily_ret),
        "sharpe": sharpe_ratio(daily_ret),
        "max_drawdown": max_drawdown(equity_curve),
        "final_equity": float(equity_curve.iloc[-1]),
    }
    if trades is not None and "pnl" in trades.columns:
        stats["win_rate"] = win_rate(trades)
    if returns is not None:
        stats["sharpe_from_returns"] = sharpe_ratio(returns)
    return stats
