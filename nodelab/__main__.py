"""Start NodeLab: python -m nodelab"""
import argparse
import json
import os
import socket
import threading
import urllib.request
import webbrowser

from . import __version__


def running(port):
    """The version of the NodeLab that uses the port, or None for an older version or another program."""
    q = urllib.request.Request(f"http://127.0.0.1:{port}/api/version", headers={"X-NodeLab-Session": "0" * 32})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(q, timeout=5) as r:
            return json.loads(r.read(1000))["nodelab"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def main():
    a = argparse.ArgumentParser(prog="python -m nodelab")
    a.add_argument("--no-browser", action="store_true", help="öppna inte webbläsaren")
    q = a.parse_args()
    port = int(os.environ.get("PORT", "8000"))
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", port)) == 0:
            if running(port) == __version__:
                print(f"NodeLab {__version__} är redan igång: http://127.0.0.1:{port}")
                if not q.no_browser:
                    webbrowser.open(f"http://127.0.0.1:{port}")
                return
            raise SystemExit(f"NodeLab startade inte. Port {port} används av ett annat program eller en äldre version av NodeLab.\n"
                             "Stäng den gamla terminalen, eller tryck Ctrl+C i den, och starta igen.")
    if not q.no_browser:
        threading.Timer(1.5, webbrowser.open, [f"http://127.0.0.1:{port}"]).start()
    print(f"NodeLab {__version__} är igång: http://127.0.0.1:{port}  Avsluta med Ctrl+C.", flush=True)
    import uvicorn
    # proxy_headers is off so that the access check sees the real connection.
    uvicorn.run("nodelab.api:app", host="127.0.0.1", port=port, log_level="warning", proxy_headers=False, server_header=False)


if __name__ == "__main__":
    main()
