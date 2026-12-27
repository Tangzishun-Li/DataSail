"""Start a self-contained local DataSail instance in the extracted folder."""
import argparse
import os
from pathlib import Path
import secrets
import socket
import sys
import threading
import time
import webbrowser

import uvicorn


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", default=8000, type=int, choices=range(1, 65536), metavar="PORT")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    data = root / "data"
    data.mkdir(exist_ok=True)
    os.chdir(data)
    sys.path.insert(0, str(root / "backend"))

    # Keep local files and accounts separate from any developer or server settings.
    for key in list(os.environ):
        if key.startswith(("DATASAIL_", "AI_")) or key == "ENCRYPTION_KEY":
            del os.environ[key]
    url = f"http://127.0.0.1:{args.port}"
    os.environ.update(
        DATASAIL_DATA_DIR=".",
        DATASAIL_ENVIRONMENT="local",
        DATASAIL_JWT_SECRET=secrets.token_urlsafe(48),
        DATASAIL_REDIS_URL="",
        DATASAIL_CORS_ORIGINS=url,
    )

    with socket.socket() as listener:
        try:
            listener.bind(("127.0.0.1", args.port))
        except OSError as exc:
            raise SystemExit(
                f"Cannot open {url} ({exc}). Close the other service or run "
                "Run-DataSail.cmd --port 8001."
            ) from exc

        from app.preview import app

        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_config=None))

        def open_browser():
            while not server.started and not server.should_exit:
                time.sleep(0.1)
            if server.started:
                webbrowser.open(url)

        print(f"\nDataSail   {url}\nData       {data}\nPress Ctrl+C to stop.\n", flush=True)
        if not args.no_browser:
            threading.Thread(target=open_browser, daemon=True).start()
        server.run(sockets=[listener])
        if not server.started:
            raise SystemExit("DataSail could not start. Check data/logs/app.log.")


if __name__ == "__main__":
    main()
