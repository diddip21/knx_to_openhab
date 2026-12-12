import sys

from web_ui.backend.storage import load_config

if sys.version_info < (3, 13):
    raise RuntimeError("KNX to openHAB requires Python 3.13 or newer")

conf = load_config()

# Default settings
bind_host = conf.get("bind_host", "127.0.0.1")
port = conf.get("port", 8085)

# Gunicorn settings
bind = f"{bind_host}:{port}"
workers = 1
# A model format switch quiesces openHAB and can need bounded recovery starts.
# Keep the synchronous deployment request alive through that transaction.
timeout = 600
accesslog = "-"
errorlog = "-"
# Reload on code changes if needed (optional)
# reload = False
