"""Stratégies de trading : base abstraite + implémentations concrètes.

Principes de conception :
- Les indicateurs sont pré-calculés une seule fois dans __init__ (vectorisé).
- Le moteur de backtest appelle `advance()` pour déplacer le curseur d'une
  barre, puis `next_signal()` pour obtenir le signal voulu à cette barre.
- `on_trade()` est rappelé après chaque exécution pour tenir l'état à jour.
"""

from __future__ import annotations
from typing import Optional
import numpy as np
import pandas as pd


class Strategy:
    """Classe de base abstraite des stratégies.

    Args:
        data: DataFrame OHLCV indexé par dates.
    """

    def __init__(self, data: pd.DataFrame):
        self.data = data
        self.i = 0  # curseur de barre courante
        self.position: int = 0  # 1 long, -1 short, 0 à plat

    def advance(self) -> None:
        """Avance le curseur d'une barre (appelé par le backtest)."""
        self.i += 1

    def next_signal(self) -> int:
        """Signal voulu à la barre courante : 1 (long), -1 (court) ou 0."""
        raise NotImplementedError

    def on_trade(self, direction: int, price: float) -> None:
        """Rappel exécuté par le backtest après une ouverture/fermeture.

        Args:
            direction: 1 si entrée longue / sortie courte, -1 sinon.
            price: Prix d'exécution.
        """
        self.position = direction


class MACrossoverStrategy(Strategy):
    """Croisement de moyennes mobiles (trend-following).

    Long quand la MA courte est au-dessus de la MA longue, court sinon.
    """

    risk_profile = "ma"

    def __init__(self, data: pd.DataFrame, short_window: int = 20,
                 long_window: int = 50):
        super().__init__(data)
        self.short_window = short_window
        self.long_window = long_window
        close = data["close"]
        self.short_ma = close.rolling(short_window).mean()
        self.long_ma = close.rolling(long_window).mean()

    def next_signal(self) -> int:
        sma = self.short_ma.iloc[self.i]
        lma = self.long_ma.iloc[self.i]
        if pd.isna(sma) or pd.isna(lma):
            return 0
        return 1 if sma > lma else -1


class RSIReversionStrategy(Strategy):
    """Réversion à la moyenne via le RSI de Wilder.

    Se place long en survente et short en surachat; ferme les positions au
    retour au niveau de sortie.
    """

    risk_profile = "rsi"

    def __init__(self, data: pd.DataFrame, period: int = 14,
                 oversold: float = 30.0, exit_level: float = 50.0,
                 overbought: float = 70.0):
        super().__init__(data)
        close = data["close"]
        delta = close.diff()
        gain = delta.clip(lower=0)
        loss = (-delta).clip(lower=0)
        avg_gain = gain.ewm(alpha=1 / period, adjust=False).mean()
        avg_loss = loss.ewm(alpha=1 / period, adjust=False).mean()
        rs = avg_gain / avg_loss.replace(0, np.nan)
        self.rsi = 100 - (100 / (1 + rs))
        self.oversold = oversold
        self.overbought = overbought
        self.exit_level = exit_level

    def next_signal(self) -> int:
        r = self.rsi.iloc[self.i]
        if pd.isna(r):
            return 0
        if self.position == 1:
            return 0 if r > self.exit_level else 1
        if self.position == -1:
            return 0 if r < self.exit_level else -1
        if r < self.oversold:  # achat (réversion)
            return 1
        if r > self.overbought:  # vente (réversion)
            return -1
        return 0


class RSIMACrossoverStrategy(Strategy):
    """Signal RSI confirmé par la tendance ou le croisement des moyennes."""

    risk_profile = "combined"

    def __init__(self, data: pd.DataFrame, rsi_period: int = 14,
                 oversold: float = 30.0, overbought: float = 70.0,
                 short_window: int = 20, long_window: int = 50):
        super().__init__(data)
        close = data["close"]
        delta = close.diff()
        gain = delta.clip(lower=0)
        loss = (-delta).clip(lower=0)
        avg_gain = gain.ewm(alpha=1 / rsi_period, adjust=False).mean()
        avg_loss = loss.ewm(alpha=1 / rsi_period, adjust=False).mean()
        rs = avg_gain / avg_loss.replace(0, np.nan)
        self.rsi = 100 - (100 / (1 + rs))
        self.oversold = oversold
        self.overbought = overbought
        self.short_ma = close.rolling(short_window).mean()
        self.long_ma = close.rolling(long_window).mean()

    def next_signal(self) -> int:
        rsi_value = self.rsi.iloc[self.i]
        short_ma = self.short_ma.iloc[self.i]
        long_ma = self.long_ma.iloc[self.i]
        if pd.isna(rsi_value) or pd.isna(short_ma) or pd.isna(long_ma):
            return self.position

        rsi_direction = 0
        ma_direction = 0
        if self.i > 0:
            previous_rsi = self.rsi.iloc[self.i - 1]
            previous_short = self.short_ma.iloc[self.i - 1]
            previous_long = self.long_ma.iloc[self.i - 1]
            if not pd.isna(previous_rsi):
                if previous_rsi >= self.oversold and rsi_value < self.oversold:
                    rsi_direction = 1
                elif previous_rsi <= self.overbought and rsi_value > self.overbought:
                    rsi_direction = -1
            if not pd.isna(previous_short) and not pd.isna(previous_long):
                if previous_short <= previous_long and short_ma > long_ma:
                    ma_direction = 1
                elif previous_short >= previous_long and short_ma < long_ma:
                    ma_direction = -1

        candidates = [direction for direction in (rsi_direction, ma_direction) if direction]
        if not candidates or any(direction != candidates[0] for direction in candidates):
            return self.position

        direction = candidates[0]
        ma_trend = 1 if short_ma > long_ma else -1
        rsi_confirms = rsi_value < self.oversold if direction > 0 else \
            rsi_value > self.overbought
        combined = len(candidates) > 1 or \
            (rsi_direction == direction and ma_trend == direction) or \
            (ma_direction == direction and rsi_confirms)
        return direction if combined else self.position
