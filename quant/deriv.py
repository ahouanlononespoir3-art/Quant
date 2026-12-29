"""Client WebSocket pour l'API Deriv (données de marché).

Endpoints utilisés :
    - `active_symbols` : liste des symboles disponibles (indices synthétiques)
    - `ticks_history`  : historique de ticks et de bougies OHLCV

Basé sur la documentation publique Deriv :
https://api.deriv.com/websockets/
"""

from __future__ import annotations

import asyncio
import json

import pandas as pd

try:
    import websockets
except ImportError:  # pragma: no cover
    websockets = None

DERIV_URL = "wss://api.derivws.com/trading/v1/options/ws/public"
DEFAULT_APP_ID = 1089


class DerivError(Exception):
    """Erreur retournée par l'API Deriv."""


class DerivClient:
    """Client asyncio minimal pour l'API WebSocket Deriv.

    Usage (asyncio) :
        client = DerivClient()
        await client.connect()
        symbols = await client.active_symbols()
        df = await client.get_ohlcv("R_75", count=5000, granularity=3600)
        await client.close()
    """

    def __init__(self, url: str = DERIV_URL):
        self.url = url
        self.ws = None
        self._req_id = 0

    async def connect(self) -> None:
        if websockets is None:
            raise DerivError("Paquet 'websockets' manquant : pip install websockets")
        self.ws = await websockets.connect(self.url)

    async def close(self) -> None:
        if self.ws:
            await self.ws.close()
            self.ws = None

    async def _request(self, payload: dict, timeout: float = 15.0) -> dict:
        """Envoie une requête et attend la réponse correspondante.

        Deriv répond sur le même canal avec un champ 'req_id' (si fourni)
        ou 'msg_type' identique. On matche ici sur req_id.

        Args:
            payload: Message JSON à envoyer (peut contenir 'req_id').
            timeout: Délai d'attente en secondes.

        Returns:
            Dictionnaire de la réponse.

        Raises:
            DerivError: si erreur API, timeout ou connexion perdue.
        """
        if not self.ws:
            raise DerivError("Client non connecté : appeler connect() d'abord.")

        self._req_id += 1
        payload["req_id"] = self._req_id
        await self.ws.send(json.dumps(payload))

        while True:
            raw = await asyncio.wait_for(self.ws.recv(), timeout=timeout)
            msg = json.loads(raw)
            if msg.get("req_id") == self._req_id:
                if msg.get("error"):
                    raise DerivError(
                        f"{msg['error'].get('code', '')}: "
                        f"{msg['error'].get('message', '')}"
                    )
                return msg
            # sinon : message push non sollicité (tick) -> ignorer
            _ = msg

    async def active_symbols(self) -> list[dict]:
        """Retourne la liste des symboles et leurs infos."""
        resp = await self._request({"active_symbols": "brief"})
        return resp.get("active_symbols", [])

    def filter_synthetic(self, symbols: list[dict]) -> pd.DataFrame:
        """Ne conserve que les indices synthétiques.

        Condition principale : `market == "synthetic_index"` (champ renvoyé
        par `active_symbols`). Des mots-clés en secours couvrent les variantes
        de nommage/anciens symboles.
        """
        keywords = ("synthetic", "volatility", "crash", "boom", "jump",
                    "step index", "high frequency", "high-frequency")
        non_index_submarkets = {"forex_basket", "commodity_basket"}
        rows = []
        for sym in symbols:
            symbol = sym.get("symbol") or sym.get("underlying_symbol", "")
            market = (sym.get("market") or "").lower()
            submarket = (sym.get("submarket") or "").lower()
            if submarket in non_index_submarkets:
                continue
            name = (
                sym.get("display_name")
                or sym.get("underlying_symbol_name")
                or ""
            ).lower()
            mkt_name = (sym.get("market_display_name") or "").lower()
            haystack = f"{submarket} {name} {mkt_name}"
            is_synth = (
                market == "synthetic_index"
                or any(k in haystack for k in keywords)
                or symbol.startswith("R_")
                or symbol.startswith("1HZ")
                or symbol.startswith("JD")
                or symbol.startswith("CRASH")
                or symbol.startswith("BOOM")
                or symbol.startswith("HF")
                or "STEP" in symbol.upper()
            )
            if is_synth:
                rows.append({
                    "symbol": symbol,
                    "display_name": (
                        sym.get("display_name")
                        or sym.get("underlying_symbol_name")
                        or ""
                    ),
                    "market": sym.get("market", ""),
                    "submarket": sym.get("submarket", ""),
                })
        return pd.DataFrame(rows)

    async def get_ohlcv(self, symbol: str, count: int = 5000,
                        granularity: int = 3600) -> pd.DataFrame:
        """Récupère l'historique des bougies OHLCV pour un symbole.

        Args:
            symbol: Symbole Deriv (ex: 'R_75').
            count: Nombre de bougies à récupérer (défaut 5000, max API).
            granularity: Taille de bougie en secondes (60, 120, 180, 300,
                         600, 900, 1800, 3600, 14400, 28800, 86400).

        Returns:
            DataFrame indexé par la date d'ouverture de la bougie, avec
            colonnes open, high, low, close, volume.
        """
        payload = {
            "ticks_history": symbol,
            "adjust_start_time": 1,
            "granularity": granularity,
            "count": count,
            "end": "latest",
            "style": "candles",
        }
        resp = await self._request(payload, timeout=30.0)

        candles = resp.get("candles", [])
        if not candles:
            raise DerivError(f"Aucune bougie retournée pour {symbol}")

        rows = []
        for c in candles:
            rows.append({
                "open": c["open"],
                "high": c["high"],
                "low": c["low"],
                "close": c["close"],
                "volume": c.get("volume", 0.0),
                "epoch": c["epoch"],
            })
        df = pd.DataFrame(rows)
        df["datetime"] = pd.to_datetime(df["epoch"], unit="s", utc=True)
        df = df.set_index("datetime")[["open", "high", "low", "close", "volume"]]
        return df.sort_index()

    async def verify_connection(self) -> bool:
        """Vérifie que la connexion et l'authentification fonctionnent."""
        try:
            resp = await self._request({"time": 1}, timeout=10.0)
            return bool(resp.get("time"))
        except Exception:
            return False


async def fetch_ohlcv(symbol: str, count: int = 5000, granularity: int = 3600,
                      url: str = DERIV_URL) -> pd.DataFrame:
    """Helper async : connecte, télécharge et ferme."""
    client = DerivClient(url)
    try:
        await client.connect()
        df = await client.get_ohlcv(symbol, count=count, granularity=granularity)
        return df
    finally:
        await client.close()


def run(fetch, symbol: str, count: int = 5000, granularity: int = 3600,
        url: str = DERIV_URL) -> pd.DataFrame:
    """Point d'entrée synchrone : exécute la coroutine dans un event loop."""
    return asyncio.run(fetch(symbol, count=count, granularity=granularity, url=url))
