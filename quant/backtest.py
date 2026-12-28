"""Moteur de backtest événementiel avec coûts de transaction.

Le moteur avance barre par barre, interroge la stratégie et exécute les
ordres en appliquant une commission proportionnelle et un slippage.

Position unique (tout-aller long/short) ; le signal de la stratégie est la
position désirée : 1 (long), -1 (short), 0 (à plat). Le moteur ferme la
position courante dès que le signal ne la confirme plus.
"""

from __future__ import annotations
from dataclasses import dataclass, field
import numpy as np
import pandas as pd

from .strategy import Strategy
from . import metrics


@dataclass
class Trade:
    """Une opération aller-retour (entrée puis sortie)."""
    entry_date: pd.Timestamp
    exit_date: pd.Timestamp
    direction: int                 # +1 long, -1 short
    entry_price: float
    exit_price: float
    size: float                    # nombre d'unités
    pnl: float = 0.0               # profit net de commission (devise)
    pnl_pct: float = 0.0           # profit brut en % du prix d'entrée
    commission: float = 0.0        # commission totale (entrée + sortie)
    stop_loss: float = 0.0         # SL initial figé à l'entrée
    take_profit: float = 0.0       # TP figé à l'entrée
    final_stop_loss: float = 0.0   # SL après trailing stop
    exit_reason: str = ""

    @property
    def holding_days(self) -> int:
        return (self.exit_date - self.entry_date).days

    def __str__(self) -> str:
        return (f"{'LONG' if self.direction > 0 else 'SHORT':5s} "
                f"{self.entry_date.date()} -> {self.exit_date.date()} "
                f"@ {self.entry_price:.2f} -> {self.exit_price:.2f} "
                f"| PnL {self.pnl:+8.2f} ({self.pnl_pct:+.2%})")


@dataclass
class TradeLog:
    """Registre des trades et statistiques descriptives."""
    trades: list[Trade] = field(default_factory=list)

    def __len__(self) -> int:
        return len(self.trades)

    def to_dataframe(self) -> pd.DataFrame:
        if not self.trades:
            return pd.DataFrame(columns=["direction", "entry_date",
                                         "exit_date", "entry_price",
                                         "exit_price", "size", "pnl",
                                         "pnl_pct", "commission", "stop_loss",
                                         "take_profit", "final_stop_loss",
                                         "exit_reason"])
        return pd.DataFrame([t.__dict__ for t in self.trades])

    def describe(self) -> dict:
        df = self.to_dataframe()
        if df.empty:
            return {"n_trades": 0}
        pnl = df["pnl"]
        losses = pnl[pnl < 0].sum()
        holding = [t.holding_days for t in self.trades]
        return {
            "n_trades": len(df),
            "win_rate": float((pnl > 0).mean()),
            "avg_pnl": float(pnl.mean()),
            "avg_pnl_pct": float(df["pnl_pct"].mean()),
            "profit_factor": float(pnl[pnl > 0].sum() / -losses) if losses else float("inf"),
            "avg_holding_days": float(sum(holding) / len(holding)) if holding else 0.0,
        }


class Backtest:
    """Moteur de backtest pour une stratégie sur un actif.

    Args:
        strategy: Instance de Strategy (liée à ses données).
        data: DataFrame OHLCV aligné sur les données de la stratégie.
        initial_capital: Capital de départ en devise.
        commission: Taux par tranche (0.001 = 10 bp ; appliqué à
                    l'ouverture ET à la fermeture).
        slippage: Slippage en fraction du prix (0.0005 = 5 bp), défavorable.
        position_size: Fraction du capital engagée (1.0 = tout-aller).
    """

    def __init__(
        self,
        strategy: Strategy,
        data: pd.DataFrame,
        initial_capital: float = 10_000.0,
        commission: float = 0.001,
        slippage: float = 0.0005,
        position_size: float = 1.0,
    ):
        self.strategy = strategy
        self.data = data
        self.initial_capital = initial_capital
        self.commission = commission
        self.slippage = slippage
        self.position_size = position_size

        self.cash = initial_capital
        self.position = 0.0            # unités détenues (signé)
        self.entry_price = 0.0
        self.entry_date: pd.Timestamp | None = None
        self.entry_direction = 0
        self.atr_period = 14
        self.trailing_atr_multiple = 1.0
        self.trailing_activation_r = 1.0
        self._atr = self._calculate_atr()
        self.stop_loss: float | None = None
        self.initial_stop_loss: float | None = None
        self.take_profit: float | None = None
        self.entry_atr = 0.0
        self.initial_risk = 0.0
        self.trade_log = TradeLog()
        self.equity_curve: pd.Series | None = None

    # ------------------------------------------------------------------
    def _calculate_atr(self) -> pd.Series:
        high = self.data["high"]
        low = self.data["low"]
        close = self.data["close"]
        previous_close = close.shift(1)
        true_range = pd.concat(
            [
                high - low,
                (high - previous_close).abs(),
                (low - previous_close).abs(),
            ],
            axis=1,
        ).max(axis=1)
        atr = pd.Series(np.nan, index=self.data.index, dtype=float)
        if len(true_range) < self.atr_period:
            return atr
        atr.iloc[self.atr_period - 1] = true_range.iloc[:self.atr_period].mean()
        for i in range(self.atr_period, len(true_range)):
            atr.iloc[i] = (
                atr.iloc[i - 1] * (self.atr_period - 1) + true_range.iloc[i]
            ) / self.atr_period
        return atr

    def _signal_levels(
        self, index: int, direction: int, entry_price: float
    ) -> tuple[float, float, float] | None:
        atr_value = float(self._atr.iloc[index])
        if index < self.atr_period - 1 or not np.isfinite(atr_value) or atr_value <= 0:
            return None

        profile = getattr(self.strategy, "risk_profile", "ma")
        if profile == "combined":
            history = self.data.iloc[max(0, index - 25):index + 1]
            highs = history["high"].to_numpy()
            lows = history["low"].to_numpy()
            swing_highs: list[float] = []
            swing_lows: list[float] = []
            for i in range(max(2, len(history) - 24), len(history) - 2):
                if highs[i] > highs[i - 1] and highs[i] > highs[i - 2] and \
                        highs[i] >= highs[i + 1] and highs[i] >= highs[i + 2]:
                    swing_highs.append(float(highs[i]))
                if lows[i] < lows[i - 1] and lows[i] < lows[i - 2] and \
                        lows[i] <= lows[i + 1] and lows[i] <= lows[i + 2]:
                    swing_lows.append(float(lows[i]))

            supports = [level for level in swing_lows if level < entry_price]
            resistances = [level for level in swing_highs if level > entry_price]
            if not supports or not resistances:
                return None
            if direction > 0:
                stop_loss = max(supports) - atr_value * 0.25
                take_profit = min(resistances)
            else:
                stop_loss = min(resistances) + atr_value * 0.25
                take_profit = max(supports)
        else:
            stop_multiple = 1.5 if profile == "rsi" else 2.0
            stop_loss = entry_price - direction * atr_value * stop_multiple
            take_profit = entry_price + direction * atr_value * 3.0

        risk = direction * (entry_price - stop_loss)
        reward = direction * (take_profit - entry_price)
        reward_risk = reward / risk if risk > 0 else 0
        if stop_loss <= 0 or take_profit <= 0 or risk <= 0 or reward <= 0:
            return None
        if profile == "combined" and reward_risk < 2.0:
            return None
        return float(stop_loss), float(take_profit), atr_value

    def _risk_exit(self, row: pd.Series) -> tuple[float, str] | None:
        if self.stop_loss is None or self.take_profit is None:
            return None
        opening = float(row["open"])
        high = float(row["high"])
        low = float(row["low"])
        if self.entry_direction > 0:
            if low <= self.stop_loss:
                return (min(opening, self.stop_loss), "Stop Loss")
            if high >= self.take_profit:
                return (max(opening, self.take_profit), "Take Profit")
        else:
            if high >= self.stop_loss:
                return (max(opening, self.stop_loss), "Stop Loss")
            if low <= self.take_profit:
                return (min(opening, self.take_profit), "Take Profit")
        return None

    def _update_trailing_stop(self, index: int, close: float) -> None:
        if self.stop_loss is None or self.initial_risk <= 0:
            return
        atr_value = float(self._atr.iloc[index])
        if not np.isfinite(atr_value) or atr_value <= 0:
            return
        favorable_move = (close - self.entry_price) * self.entry_direction
        if favorable_move < self.initial_risk * self.trailing_activation_r:
            return
        candidate = close - self.entry_direction * atr_value * self.trailing_atr_multiple
        if self.entry_direction > 0:
            self.stop_loss = max(self.stop_loss, candidate)
        else:
            self.stop_loss = min(self.stop_loss, candidate)

    # ------------------------------------------------------------------
    def _exec_price(self, ref: float, direction: int) -> float:
        """Prix d'exécution : slippage défavorable à l'ordre."""
        return ref * (1 + self.slippage * direction)

    def _open(self, index: int, date: pd.Timestamp, price: float,
              direction: int) -> bool:
        exec_price = self._exec_price(price, direction)
        levels = self._signal_levels(index, direction, exec_price)
        if levels is None:
            return False
        self.initial_stop_loss, self.take_profit, self.entry_atr = levels
        self.stop_loss = self.initial_stop_loss
        self.initial_risk = direction * (exec_price - self.stop_loss)
        notional = self.cash * self.position_size
        fee = notional * self.commission
        self.cash -= fee
        self.position = (notional / exec_price) * direction
        self.entry_price = exec_price
        self.entry_date = date
        self.entry_direction = direction
        self.strategy.on_trade(direction, exec_price)
        return True

    def _close(self, date: pd.Timestamp, price: float, reason: str) -> None:
        exec_price = self._exec_price(price, -self.entry_direction)
        exit_notional = abs(self.position) * exec_price
        fee = exit_notional * self.commission
        if self.entry_direction > 0:
            gross = (exec_price - self.entry_price) * abs(self.position)
        else:
            gross = (self.entry_price - exec_price) * abs(self.position)
        pnl = gross - fee
        self.cash += abs(self.position) * self.entry_price + gross - fee
        pnl_pct = (exec_price - self.entry_price) / self.entry_price \
            * self.entry_direction
        self.trade_log.trades.append(Trade(
            entry_date=self.entry_date,
            exit_date=date,
            direction=self.entry_direction,
            entry_price=self.entry_price,
            exit_price=exec_price,
            size=abs(self.position),
            pnl=pnl,
            pnl_pct=pnl_pct,
            commission=fee,
            stop_loss=self.initial_stop_loss,
            take_profit=self.take_profit,
            final_stop_loss=self.stop_loss,
            exit_reason=reason,
        ))
        self.position = 0.0
        self.entry_date = None
        self.entry_direction = 0
        self.stop_loss = None
        self.initial_stop_loss = None
        self.take_profit = None
        self.entry_atr = 0.0
        self.initial_risk = 0.0
        self.strategy.on_trade(0, exec_price)

    # ------------------------------------------------------------------
    def run(self) -> tuple[pd.Series, TradeLog]:
        """Exécute le backtest. Retourne (equity_curve, trade_log)."""
        closes = self.data["close"].to_numpy()
        dates = self.data.index
        equity = np.empty(len(closes))
        self.cash = self.initial_capital
        self.position = 0.0
        self.entry_price = 0.0
        self.entry_direction = 0
        self.entry_date = None
        self.stop_loss = None
        self.initial_stop_loss = None
        self.take_profit = None
        self.entry_atr = 0.0
        self.initial_risk = 0.0
        self.strategy.i = 0
        self.strategy.position = 0
        blocked_direction = 0
        self.trade_log.trades.clear()

        for i, (date, price) in enumerate(zip(dates, closes)):
            self.strategy.i = i
            signal = self.strategy.next_signal()

            if self.position != 0:
                risk_exit = self._risk_exit(self.data.iloc[i])
                if risk_exit:
                    old_direction = self.entry_direction
                    self._close(date, risk_exit[0], risk_exit[1])
                    blocked_direction = old_direction
                else:
                    self._update_trailing_stop(i, price)
                    if signal != self.entry_direction:
                        if signal == 0 or self._signal_levels(
                            i, signal, self._exec_price(price, signal)
                        ) is not None:
                            self._close(date, price, "Signal stratégie")

            if blocked_direction and signal != blocked_direction:
                blocked_direction = 0
            if self.position == 0 and signal != 0 and signal != blocked_direction:
                if not self._open(i, date, price, signal):
                    blocked_direction = signal

            mark = price * (1 - self.slippage) if self.position > 0 else \
                   price * (1 + self.slippage) if self.position < 0 else price
            equity[i] = self.cash + abs(self.position) * mark

        self.equity_curve = pd.Series(equity, index=dates, name="equity")
        return self.equity_curve, self.trade_log

    # ------------------------------------------------------------------
    def performance(self) -> dict:
        """Métriques de performance sur la courbe d'équité et les trades."""
        if self.equity_curve is None:
            raise RuntimeError("Lancer run() d'abord.")
        curve = self.equity_curve
        daily_ret = curve.pct_change().dropna()
        stats = {
            "initial_capital": self.initial_capital,
            "final_equity": float(curve.iloc[-1]),
            "total_return": float(curve.iloc[-1] / self.initial_capital - 1),
            "cagr": metrics.cagr(daily_ret),
            "sharpe": metrics.sharpe_ratio(daily_ret),
            "sortino": metrics.sortino_ratio(daily_ret),
            "max_drawdown": metrics.max_drawdown(curve),
        }
        stats.update(self.trade_log.describe())
        return stats
