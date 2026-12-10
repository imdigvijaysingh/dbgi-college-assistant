"""Root WSGI entrypoint so `gunicorn app:app` works directly from the repository root."""

import os
from Scripts.app import app

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False, use_reloader=False)
