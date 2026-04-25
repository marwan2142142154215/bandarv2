"""
WSGI entry point for Gunicorn / Railway deployment.
Diletakkan di root project agar 'backend' bisa diimport dengan benar.
"""
import sys
import os

# Pastikan root project masuk ke Python path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from backend.app import app  # noqa: E402

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 5000)))
