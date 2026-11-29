from pathlib import Path
import sys

import requests

from app import main


def check_local_server(base_url: str = "http://127.0.0.1:8000") -> int:
    print("=== Worklaw RAG runtime diagnosis ===")
    print(f"Python executable : {sys.executable}")
    print(f"Working directory : {Path.cwd()}")
    print(f"Loaded app module : {Path(main.__file__).resolve()}")
    print(f"Static directory  : {main.static.resolve()}")
    print(f"Expected version  : {main.APP_VERSION}")
    print(f"Expected UI build : {main.FRONTEND_BUILD}")

    index_path = main.static / "index.html"
    if not index_path.exists():
        print(f"ERROR: UI file not found: {index_path}")
        return 1

    html = index_path.read_text(encoding="utf-8")
    print(f"Local UI marker   : {'OK' if 'DOCS<span>LAB</span>' in html and 'DOCUMENT Q&A' in html else 'MISMATCH'}")

    try:
        response = requests.get(f"{base_url.rstrip('/')}/api/version", timeout=3)
        if response.status_code != 200:
            print(f"Running server    : HTTP {response.status_code}")
            print("ERROR: The server does not expose the expected /api/version endpoint.")
            print("Stop the old server process and restart uvicorn from this project directory.")
            return 2

        payload = response.json()
        actual_build = payload.get("frontend_build", "missing")
        print(f"Running service   : {payload.get('service', 'unknown')}")
        print(f"Running version   : {payload.get('application_version', 'unknown')}")
        print(f"Running UI build  : {actual_build}")

        if actual_build != main.FRONTEND_BUILD:
            print("ERROR: The process listening on this URL is serving a different build.")
            print("The imported source files and the running Uvicorn process do not match.")
            print("Stop all old Uvicorn processes on this port, then restart from this directory.")
            return 3

        page = requests.get(base_url.rstrip("/") + "/", timeout=3)
        page.raise_for_status()
        if "DOCSLAB" not in page.text or "DOCUMENT Q&A" not in page.text:
            print("ERROR: The running server returned an outdated HTML page.")
            return 4

        print(f"HTML build header : {page.headers.get('X-Worklaw-RAG-Build', 'missing')}")
        print("RESULT            : Local source and running server build match.")
        return 0

    except requests.RequestException as exc:
        print(f"Running server    : unavailable ({type(exc).__name__})")
        print(f"Start the app with: python -m uvicorn app.main:app --reload")
        return 5


if __name__ == "__main__":
    raise SystemExit(check_local_server())
