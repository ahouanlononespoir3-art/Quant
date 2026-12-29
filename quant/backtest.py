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
                                         "pnl_pct", "commission"])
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
        self.trade_log = TradeLog()
        self.equity_curve: pd.Series | None = None

    # ------------------------------------------------------------------
    def _exec_price(self, ref: float, direction: int) -> float:
        """Prix d'exécution : slippage défavorable à l'ordre."""
        return ref * (1 + self.slippage * direction)

    def _open(self, date: pd.Timestamp, price: float, direction: int) -> None:
        exec_price = self._exec_price(price, direction)
        notional = self.cash * self.position_size
        fee = notional * self.commission
        self.cash -= fee
        self.position = (notional / exec_price) * direction
        self.entry_price = exec_price
        self.entry_date = date
        self.entry_direction = direction
        self.strategy.on_trade(direction, exec_price)

    def _close(self, date: pd.Timestamp, price: float) -> None:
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
        ))
        self.position = 0.0
        self.entry_date = None
        self.entry_direction = 0
        self.strategy.on_trade(0, exec_price)

    # ------------------------------------------------------------------
    def run(self) -> tuple[pd.Series, TradeLog]:
        """Exécute le backtest. Retourne (equity_curve, trade_log)."""
        closes = self.data["close"].to_numpy()
        dates = self.data.index
        equity = np.empty(len(closes))
        self.cash = self.initial_capital
        self.position = 0.0
        self.trade_log.trades.clear()

        for i, (date, price) in enumerate(zip(dates, closes)):
            self.strategy.i = i
            signal = self.strategy.next_signal()

            if self.position != 0 and signal != self.entry_direction:
                # sortie (signal opposé ou retour à plat)
                self._close(date, price)

            if self.position == 0 and signal != 0:
                self._open(date, price, signal)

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
