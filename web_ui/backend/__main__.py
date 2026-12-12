"""Entry point for running the web UI backend as a module.

Usage: python -m web_ui.backend
"""

import sys

if __name__ == "__main__":
    if sys.version_info < (3, 13):
        raise SystemExit("KNX to openHAB requires Python 3.13 or newer")

    from .app import FLASK_AVAILABLE, app, cfg

    if not FLASK_AVAILABLE:
        print("Flask is not installed. Please install requirements to run the server.")
        exit(1)

    host = cfg.get("bind_host", "127.0.0.1")
    port = cfg.get("port", 8080)
    print(f"Starting Flask server on {host}:{port}...")
    app.run(host=host, port=port, debug=False)
