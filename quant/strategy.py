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

    Se place long lorsque le RSI est sous `oversold` et couvre la position
    lorsque le RSI repasse au-dessus de 50 (méandreur de réversion propre).
    """

    def __init__(self, data: pd.DataFrame, period: int = 14,
                 oversold: float = 30.0, exit_level: float = 50.0):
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
        self.exit_level = exit_level

    def next_signal(self) -> int:
        r = self.rsi.iloc[self.i]
        if pd.isna(r):
            return 0
        if r < self.oversold:  # achat (réversion)
            return 1
        if self.position == 1 and r > self.exit_level:  # sortie longue
            return 0
        return 0
