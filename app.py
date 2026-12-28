"""Flask app with Server-Sent Events for live trading dashboard."""

from __future__ import annotations

import asyncio
import json
import threading
from datetime import datetime
from typing import Generator

from flask import Flask, render_template, Response, jsonify, request
from flask_cors import CORS

from quant.live_engine import (
    LiveEngine,
    get_engine,
    SignalEvent,
    Position,
    _engine,
)


app = Flask(__name__, template_folder="templates", static_folder="static")
CORS(app)  # autorise les requêtes cross-origin (pour le frontend)


# ---------------------------------------------------------------
# Helper : générateur SSE
# ---------------------------------------------------------------

def events_generator() -> Generator[str, None, None]:
    """Yield SSE events from the global engine's queue."""
    engine = get_engine()
    # S'assurer que le moteur est actif
    if engine is None:
        engine = LiveEngine()
        engine.start()

    while True:
        try:
            event = engine.queue.get(timeout=1.0)
            # Format SSE standard
            data = json.dumps(event, ensure_ascii=False)
            yield f"data: {data}\n\n"
        except Exception:  # Empty queue timeout, just keep stream alive
            yield ": keep-alive\n\n"


# ---------------------------------------------------------------
# Routes
# ---------------------------------------------------------------

@app.route("/")
def index():
    """Page dashboard principale."""
    return render_template("dashboard.html")


@app.route("/api/events")
def sse_events():
    """Endpoint SSE pour les mises à jour en temps réel."""
    return Response(events_generator(), mimetype="text/event-stream")


@app.route("/api/state")
def api_state():
    """Retourne l'état JSON du moteur (positions, cash, etc.)."""
    engine = get_engine()
    state = engine.get_state()
    return jsonify(state)


@app.route("/api/strategies", methods=["GET", "POST"])
def api_strategies():
    """Configurer / récupérer les paramètres des stratégies."""
    engine = get_engine()
    if request.method == "POST":
        data = request.get_json()
        # Mettre à jour les paramètres via le moteur
        if data.get("rsi_oversold") is not None:
            engine._rsi_oversold = float(data["rsi_oversold"])
        if data.get("rsi_overbought") is not None:
            engine._rsi_overbought = float(data["rsi_overbought"])
        if data.get("ma_short") is not None:
            engine._ma_short = int(data["ma_short"])
        if data.get("ma_long") is not None:
            engine._ma_long = int(data["ma_long"])
        if data.get("symbols") is not None:
            # Arrêt + restart avec nouveaux symboles
            engine.stop()
            symbols = data["symbols"]
            engine.__init__(symbols=symbols)
            engine.start()
        # Réponse d'état
        state = engine.get_state()
        return jsonify({"status": "ok", "state": state})
    # GET : paramètres actuels
    engine = get_engine()
    return jsonify(
        {
            "strategies": engine.strategies,
            "symbols": engine.symbols,
            "rsi_oversold": engine._rsi_oversold,
            "rsi_overbought": engine._rsi_overbought,
            "ma_short": engine._ma_short,
            "ma_long": engine._ma_long,
        }
    )


@app.route("/api/stop", methods=["POST"])
def api_stop():
    """Arrêter le moteur de trading en temps réel."""
    global _engine
    if _engine:
        _engine.stop()
        _engine = None
    return jsonify({"status": "stopped"})


# ---------------------------------------------------------------
# Lancement
# ---------------------------------------------------------------

def main():
    print(
        "╔══════════════════════════════════════════════╗"
    )
    print("║    QUANT LIVE DASHBOARD (Flask + SSE)       ║")
    print("╚══════════════════════════════════════════════╝\n")
    print("Démarrage du serveur sur http://127.0.0.1:5000\n")
    print("Accès :")
    print("  • Dashboard : http://127.0.0.1:5000")
    print("  • Flux SSE   : http://127.0.0.1:5000/api/events")
    print("  • État JSON  : http://127.0.0.1:5000/api/state\n")
    print("Contrôles :")
    print("  • POST /api/strategies  -> JSON (rsi_oversold, ma_short, etc.)")
    print("  • POST /api/stop        -> Arrêter le moteur\n")
    app.run(host="127.0.0.1", port=5000, debug=False, threaded=True)


if __name__ == "__main__":
    main()
