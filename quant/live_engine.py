"""Moteur de trading en temps réel sur l'API WebSocket Deriv.

Utilise une connexion WebSocket Deriv pour recevoir les ticks en continu,
calcule les indicateurs de chaque stratégie, génère les signaux et les
pousse via un queue.Queue vers le serveur Flask (SSE).

Classes principales :
    - LiveEngine   : orchestrateur du flux tick -> indicateur -> signal
    - TickBuffer  : buffer circulaire de ticks (fenêtre glissante)
    - SignalEvent : signal généré par une stratégie
"""

from __future__ import annotations

import asyncio
import json
import queue
import threading
import time
import numpy as np
import pandas as pd
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

try:
    import websockets
except ImportError:
    websockets = None

from quant.deriv import DERIV_URL
from quant.strategy import MACrossoverStrategy, RSIReversionStrategy


# -------------------------------------------------------------------
# Types et structures de données
# -------------------------------------------------------------------

@dataclass
class SignalEvent:
    """Un signal de trading généré en temps réel."""
    timestamp: str
    symbol: str
    strategy: str
    direction: int          # 1 long, -1 short, 0 sortie
    signal_name: str        # ex: "MA crossover long"
    price: float
    rsi: Optional[float] = None
    ma_short: Optional[float] = None
    ma_long: Optional[float] = None
    confidence: float = 0.0  # 0-1
    reason: str = ""


@dataclass
class Position:
    """Position actuellement tenue par le moteur."""
    symbol: str
    direction: int          # 1 long, -1 short, 0 plat
    entry_price: float
    entry_time: str
    current_price: float
    unrealized_pnl: float = 0.0
    unrealized_pnl_pct: float = 0.0
    size: float = 1.0
    stop_loss: float = 0.0
    take_profit: float = 0.0


@dataclass
class TickBuffer:
    """Buffer circulaire de prix récents pour le calcul d'indicateurs."""
    max_size: int

    def __post_init__(self):
        self._prices: list[float] = []
        self._times: list[str] = []

    def push(self, price: float, time_ms: int) -> None:
        self._prices.append(price)
        self._times.append(
            pd.to_datetime(time_ms, unit="ms", utc=True).isoformat()
        )
        if len(self._prices) > self.max_size:
            self._prices.pop(0)
            self._times.pop(0)

    @property
    def prices(self) -> list[float]:
        return self._prices

    @property
    def last_price(self) -> Optional[float]:
        return self._prices[-1] if self._prices else None

    def to_series(self) -> pd.Series:
        return pd.Series(self._prices, index=pd.to_datetime(self._times))


# -------------------------------------------------------------------
# Indicateurs temps réel (sur buffer)
# -------------------------------------------------------------------

def calc_sma(prices: list[float], window: int) -> Optional[float]:
    if len(prices) < window:
        return None
    return float(np.mean(prices[-window:]))


def calc_ema(prices: list[float], window: int) -> Optional[float]:
    if len(prices) < window:
        return None
    df = pd.Series(prices)
    return float(df.ewm(span=window, adjust=False).mean().iloc[-1])


def calc_rsi(prices: list[float], period: int = 14) -> Optional[float]:
    if len(prices) < period + 1:
        return None
    s = pd.Series(prices)
    delta = s.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
    loss = (-delta).clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    return float((100 - 100 / (1 + rs)).iloc[-1])


# -------------------------------------------------------------------
# Moteur principal
# -------------------------------------------------------------------

class LiveEngine:
    """Orchestrateur du trading en temps réel.

    Se connecte à la WebSocket Deriv, maintient un buffer de ticks,
    calcule les indicateurs, génère des signaux et les pousse vers
    un queue.Queue lisible par le serveur Flask (SSE).

    Usage :
        engine = LiveEngine(symbols=["R_75", "R_50"])
        engine.start()
        # Lire events depuis engine.queue
        engine.stop()
    """

    def __init__(
        self,
        symbols: list[str] | None = None,
        strategies: list[str] | None = None,
        initial_capital: float = 10_000.0,
        commission: float = 0.001,
        tick_buffer_size: int = 5000,
    ):
        self.symbols = symbols or ["R_75"]
        self.strategies = strategies or ["rsi_reversion", "croisement_ma"]
        self.initial_capital = initial_capital
        self.commission = commission
        self.tick_buffer_size = tick_buffer_size

        self._thread: Optional[threading.Thread] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._stop_event = threading.Event()
        self.queue: queue.Queue[dict] = queue.Queue(maxsize=500)

        # État par symbole
        self._buffers: dict[str, TickBuffer] = {
            s: TickBuffer(max_size=tick_buffer_size) for s in self.symbols
        }
        self._positions: dict[str, Position] = {}
        self._cash = initial_capital
        self._equity_history: list[dict] = []
        self._equity_history_max = 2000

        # Params par stratégie
        self._ma_short = 20
        self._ma_long = 50
        self._rsi_period = 14
        self._rsi_oversold = 30.0
        self._rsi_overbought = 70.0

        self._connected = False

    # ------------------------------------------------------------------
    # Position management
    # ------------------------------------------------------------------

    def _open_position(self, symbol: str, direction: int, price: float,
                       time_str: str) -> None:
        self._positions[symbol] = Position(
            symbol=symbol,
            direction=direction,
            entry_price=price,
            entry_time=time_str,
            current_price=price,
            unrealized_pnl=0.0,
            unrealized_pnl_pct=0.0,
            size=self._cash * 1.0 / price,
            stop_loss=0.0,
            take_profit=0.0,
        )
        self._push_event("position_opened", {
            "symbol": symbol,
            "direction": direction,
            "entry_price": price,
            "entry_time": time_str,
        })

    def _close_position(self, symbol: str, price: float,
                        time_str: str) -> None:
        pos = self._positions.get(symbol)
        if not pos:
            return
        pnl_pct = (price - pos.entry_price) / pos.entry_price * pos.direction
        pnl = self._cash * pnl_pct * (1 - self.commission * 2)
        self._cash = max(0.01, self._cash + pnl)
        self._push_event("position_closed", {
            "symbol": symbol,
            "exit_price": price,
            "exit_time": time_str,
            "pnl": pnl,
            "pnl_pct": pnl_pct,
            "cash": self._cash,
        })
        del self._positions[symbol]

    def _update_positions(self, symbol: str, price: float,
                          time_str: str) -> None:
        """Met à jour le PnL non-réalisé de la position."""
        pos = self._positions.get(symbol)
        if not pos:
            return
        pos.current_price = price
        pnl_pct = (price - pos.entry_price) / pos.entry_price * pos.direction
        pos.unrealized_pnl = self._cash * pnl_pct
        pos.unrealized_pnl_pct = pnl_pct
        self._push_event("position_updated", {
            "symbol": symbol,
            "current_price": price,
            "unrealized_pnl": pos.unrealized_pnl,
            "unrealized_pnl_pct": pos.unrealized_pnl_pct,
        })

    def _record_equity(self, symbol: str, price: float, time_str: str) -> None:
        # Équité = cash + valeur des positions longues - valeur engagée
        pos = self._positions.get(symbol)
        pos_value = 0.0
        if pos:
            pos_value = self._cash * pos.unrealized_pnl_pct
        equity = self._cash + pos_value
        self._equity_history.append({
            "time": time_str,
            "equity": round(equity, 2),
            "cash": round(self._cash, 2),
            "position_value": round(pos_value, 2),
        })
        if len(self._equity_history) > self._equity_history_max:
            self._equity_history.pop(0)

    def _push_event(self, event_type: str, data: dict) -> None:
        event = {"type": event_type, "time": datetime.utcnow().isoformat(), **data}
        try:
            self.queue.put_nowait(event)
        except queue.Full:
            try:
                self.queue.get_nowait()
                self.queue.put_nowait(event)
            except queue.Empty:
                pass

    # ------------------------------------------------------------------
    # Stratégies temps réel
    # ------------------------------------------------------------------

    def _eval_rsi(self, buf: TickBuffer) -> Optional[int]:
        prices = buf.prices
        rsi = calc_rsi(prices, self._rsi_period)
        if rsi is None:
            return None
        if rsi < self._rsi_oversold:
            return 1
        if rsi > self._rsi_overbought:
            return -1
        return 0

    def _eval_ma_crossover(self, buf: TickBuffer) -> Optional[int]:
        prices = buf.prices
        sma = calc_sma(prices, self._ma_short)
        lma = calc_sma(prices, self._ma_long)
        if sma is None or lma is None:
            return None
        return 1 if sma > lma else -1

    def _generate_signals(self, symbol: str) -> list[SignalEvent]:
        buf = self._buffers[symbol]
        signals = []
        ts = datetime.utcnow().isoformat()
        price = buf.last_price
        if price is None:
            return []

        # RSI
        if "rsi_reversion" in self.strategies:
            rsi = calc_rsi(buf.prices, self._rsi_period)
            direction = self._eval_rsi(buf)
            if direction is not None:
                conf = 0.5
                reason = ""
                if direction == 1:
                    reason = f"RSI={rsi:.1f} < {self._rsi_oversold} (survente)"
                    conf = min(1.0, (self._rsi_oversold - rsi) / 15 + 0.5)
                elif direction == -1:
                    reason = f"RSI={rsi:.1f} > {self._rsi_overbought} (surachat)"
                    conf = min(1.0, (rsi - self._rsi_overbought) / 15 + 0.5)
                signals.append(SignalEvent(
                    timestamp=ts, symbol=symbol,
                    strategy="RSI réversion",
                    direction=direction,
                    signal_name=f"RSI {'long' if direction > 0 else 'short'}",
                    price=price, rsi=rsi, confidence=conf,
                    reason=reason,
                ))

        # MA Crossover
        if "croisement_ma" in self.strategies:
            sma_s = calc_sma(buf.prices, self._ma_short)
            sma_l = calc_sma(buf.prices, self._ma_long)
            direction = self._eval_ma_crossover(buf)
            if direction is not None and sma_s is not None and sma_l is not None:
                conf = min(1.0, abs(sma_s - sma_l) / sma_l * 10 + 0.5)
                diff_pct = abs(sma_s - sma_l) / sma_l * 100
                signals.append(SignalEvent(
                    timestamp=ts, symbol=symbol,
                    strategy="Croisement MA",
                    direction=direction,
                    signal_name=f"MA {'bullish' if direction > 0 else 'bearish'}",
                    price=price,
                    ma_short=sma_s, ma_long=sma_l,
                    confidence=conf,
                    reason=(f"MA{self._ma_short}={sma_s:.2f} "
                            f"{'>' if sma_s > sma_l else '<'} "
                            f"MA{self._ma_long}={sma_l:.2f} "
                            f"({diff_pct:.2f}% écart)"),
                ))
        return signals

    def _decide_and_trade(self, symbol: str, price: float,
                           signals: list[SignalEvent]) -> None:
        ts = datetime.utcnow().isoformat()
        current_pos = self._positions.get(symbol)

        for sig in signals:
            if sig.direction == 0:  # sortie
                if current_pos and current_pos.direction != 0:
                    self._close_position(symbol, price, ts)
                    current_pos = None
            elif current_pos is None:  # aucune position
                self._open_position(symbol, sig.direction, price, ts)
                current_pos = self._positions.get(symbol)
            # si déjà en position : ne rien faire (wait for opposite signal)

    # ------------------------------------------------------------------
    # Boucle principale (thread séparé)
    # ------------------------------------------------------------------

    async def _connect_deriv(self, ws) -> None:
        """S'abonne aux ticks temps réel de tous les symboles."""
        for sym in self.symbols:
            await ws.send(json.dumps({
                "ticks": sym,
                "subscribe": 1,
            }))

    async def _recv_loop(self) -> None:
        if websockets is None:
            self._push_event("error", {"msg": "websockets non installé"})
            return

        retry_delay = 5
        while not self._stop_event.is_set():
            try:
                async with websockets.connect(DERIV_URL) as ws:
                    self._connected = True
                    self._push_event("status", {
                        "msg": f"Connecté Deriv | symboles : {', '.join(self.symbols)}",
                        "connected": True,
                    })
                    retry_delay = 5

                    await self._connect_deriv(ws)

                    while not self._stop_event.is_set():
                        try:
                            raw = await asyncio.wait_for(
                                ws.recv(), timeout=30.0)
                            self._handle_message(json.loads(raw))
                        except asyncio.TimeoutError:
                            # Keepalive : renouvelle les souscriptions
                            for sym in self.symbols:
                                await ws.send(json.dumps({
                                    "forget": sym,
                                }))
                                await asyncio.sleep(0.3)
                                await ws.send(json.dumps({
                                    "subscribe": 1, "ticks": sym,
                                }))
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self._connected = False
                self._push_event("status", {
                    "msg": f"Déconnecté — reconnexion dans {retry_delay}s : {exc}",
                    "connected": False,
                })
                self._stop_event.wait(timeout=retry_delay)
                retry_delay = min(retry_delay * 1.5, 120)

    def _handle_message(self, msg: dict) -> None:
        """Traite un message WebSocket Deriv."""
        # Tick stream
        if "tick" in msg:
            tick = msg["tick"]
            sym = tick.get("symbol", "")
            if sym not in self._buffers:
                return
            price = float(tick["quote"])
            time_ms = int(tick["epoch"])
            ts = pd.to_datetime(time_ms, unit="s", utc=True).isoformat()

            self._buffers[sym].push(price, time_ms)
            self._update_positions(sym, price, ts)
            self._record_equity(sym, price, ts)

            signals = self._generate_signals(sym)
            for sig in signals:
                self._push_event("signal", {
                    "timestamp": sig.timestamp,
                    "symbol": sig.symbol,
                    "strategy": sig.strategy,
                    "direction": sig.direction,
                    "signal_name": sig.signal_name,
                    "price": sig.price,
                    "rsi": sig.rsi,
                    "ma_short": sig.ma_short,
                    "ma_long": sig.ma_long,
                    "confidence": sig.confidence,
                    "reason": sig.reason,
                })
            self._decide_and_trade(sym, price, signals)

        # Candle stream (si disponible)
        elif "ohlc" in msg or "candles" in msg:
            pass  # on ne traite pas les bougies push pour l'instant

    # ------------------------------------------------------------------
    # API publique
    # ------------------------------------------------------------------

    def start(self) -> None:
        """Lance le moteur dans un thread de fond."""
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Arrête le moteur."""
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        """Point d'entrée du thread."""
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._recv_loop())
        self._loop.close()

    def get_state(self) -> dict:
        """Retourne l'état courant (positions, equity, buffers summary)."""
        equity_hist = self._equity_history[-500:] if self._equity_history else []
        return {
            "connected": self._connected,
            "cash": self._cash,
            "positions": {
                sym: {
                    "direction": p.direction,
                    "entry_price": p.entry_price,
                    "entry_time": p.entry_time,
                    "current_price": p.current_price,
                    "unrealized_pnl": p.unrealized_pnl,
                    "unrealized_pnl_pct": p.unrealized_pnl_pct,
                }
                for sym, p in self._positions.items()
            },
            "equity_history": equity_hist,
            "strategies": self.strategies,
            "symbols": self.symbols,
        }


# -------------------------------------------------------------------
# Singleton exportable (importé par app.py)
# -------------------------------------------------------------------
_engine: Optional[LiveEngine] = None


def get_engine(symbols: list[str] | None = None,
               strategies: list[str] | None = None) -> LiveEngine:
    global _engine
    if _engine is None:
        _engine = LiveEngine(symbols=symbols, strategies=strategies)
        _engine.start()
    return _engine
