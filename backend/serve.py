"""Start the web UI:  python serve.py   (run from backend/)

Same as `python main.py ui`. Host and port come from config/settings.yaml (ui), 127.0.0.1:8090 by default;
the page itself is frontend/index.html.
"""
from app.api.main import serve

if __name__ == "__main__":
    serve()
