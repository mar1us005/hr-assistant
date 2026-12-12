"""python -m hrapp  → pornește aplicația pe http://localhost:8000 și deschide browserul."""
import os
import threading
import webbrowser

import uvicorn


def main() -> None:
    port = int(os.environ.get("PORT", "8000"))
    host = os.environ.get("HOST", "127.0.0.1")
    if os.environ.get("HR_NO_BROWSER") != "1":
        threading.Timer(1.5, lambda: webbrowser.open(f"http://localhost:{port}")).start()
    uvicorn.run("hrapp.main:app", host=host, port=port)


if __name__ == "__main__":
    main()
