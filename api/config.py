"""API Vercel serverless : état du système + stratégie.

Retourne les paramètres actuels des stratégies (sans état persistant, les
serverless sont stateless — les paramètres sont envoyés par le client).
"""

from http.server import BaseHTTPRequestHandler
import json


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        body = json.dumps({
            "strategies": {
                "croisement_ma": {
                    "short_window": 20,
                    "long_window": 50,
                    "description": "Croisement de moyennes mobiles (trend-following)"
                },
                "rsi_reversion": {
                    "rsi_period": 14,
                    "oversold": 30,
                    "overbought": 70,
                    "exit_level": 50,
                    "description": "Réversion à la moyenne sur RSI de Wilder"
                },
                "rsi_ma": {
                    "rsi_period": 14,
                    "oversold": 30,
                    "overbought": 70,
                    "short_window": 20,
                    "long_window": 50,
                    "description": "Signaux RSI confirmés par un croisement de moyennes mobiles"
                }
            },
            "symbols_hint": ["R_10", "R_25", "R_50", "R_75", "R_100",
                             "JD10", "JD100", "CRASH1000", "BOOM1000", "STEP100"],
            "websocket_url": "wss://api.derivws.com/trading/v1/options/ws/public"
        }).encode()
        self.wfile.write(body)
