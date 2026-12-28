"""Génération de données OHLCV synthétiques et chargement CSV.

Les prix synthétiques suivent un processus de type GBM (mouvement brownien
géométrique) avec régimes de volatilité (volatility clustering) via un
modèle GARCH(1,1) simplifié, pour des backtests réalistes sans avoir à
télécharger de données de marché.
"""

import numpy as np
import pandas as pd


def generate_ohlcv(
    n: int = 1260,
    start_price: float = 100.0,
    mu: float = 0.12,
    sigma: float = 0.20,
    periods_per_year: int = 252,
    seed: int = 42,
) -> pd.DataFrame:
    """Generate a synthetic OHLCV DataFrame.

    Args:
        n: Number of daily bars.
        start_price: Initial price.
        mu: Annualized drift (expected return).
        sigma: Annualized volatility.
        periods_per_year: Trading days per year (252 for daily).
        seed: Random seed for reproducibility.

    Returns:
        DataFrame indexed by DatetimeIndex (business days) with
        columns open, high, low, close, volume.
    """
    rng = np.random.default_rng(seed)

    # GARCH(1,1)-like volatility clustering
    alpha, beta = 0.08, 0.90
    omega = (1 - alpha - beta) * (sigma / np.sqrt(periods_per_year)) ** 2

    daily_drift = mu / periods_per_year
    h = np.full(n, omega / (1 - alpha - beta))

    rets = np.zeros(n)
    for i in range(1, n):
        h[i] = omega + alpha * (rets[i - 1] ** 2) + beta * h[i - 1]
        rets[i] = daily_drift + np.sqrt(h[i]) * rng.standard_normal()

    close = start_price * np.exp(np.cumsum(rets))
    open_ = close * np.exp(rng.normal(0, 0.002, n))
    intraday = np.abs(rng.normal(0, 0.01, n))
    high = np.maximum(open_, close) * (1 + intraday * rng.random(n))
    low = np.minimum(open_, close) * (1 - intraday * rng.random(n))
    volume = rng.lognormal(mean=12, sigma=0.6, size=n)

    dates = pd.bdate_range("2020-01-01", periods=n)
    df = pd.DataFrame(
        {"open": open_, "high": high, "low": low, "close": close, "volume": volume},
        index=dates,
    )
    return df


def load_csv(path: str) -> pd.DataFrame:
    """Load an OHLCV CSV file.

    The file must contain at least a 'close' column. A date index is
    expected; if absent, the first column is used as index.

    Args:
        path: Path to the CSV file.

    Returns:
        DataFrame with OHLCV columns.
    """
    df = pd.read_csv(path, parse_dates=True, index_col=0)
    df.columns = [c.lower() for c in df.columns]
    for col in ("open", "high", "low", "close"):
        if col not in df.columns:
            df[col] = df["close"] if col == "close" else df.get("close", 0)
    if "volume" not in df.columns:
        df["volume"] = 0.0
    return df[["open", "high", "low", "close", "volume"]]
