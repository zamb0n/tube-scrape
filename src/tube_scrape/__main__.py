import argparse
import logging
import threading
import webbrowser

import uvicorn

from .config import get_settings
from .main import create_app


def main() -> None:
    settings = get_settings()
    parser = argparse.ArgumentParser(description="Run the tube-scrape web UI.")
    parser.add_argument("--host", default=settings.host)
    parser.add_argument("--port", type=int, default=settings.port)
    parser.add_argument("--no-browser", action="store_true", help="don't open a browser tab")
    args = parser.parse_args()

    settings.host, settings.port = args.host, args.port
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    url = f"http://{'localhost' if args.host in ('0.0.0.0', '::') else args.host}:{args.port}"
    print(f"tube-scrape running at {url}")
    if not args.no_browser:
        # Give uvicorn a moment to bind before the tab requests the page.
        threading.Timer(1.0, webbrowser.open, args=(url,)).start()
    uvicorn.run(create_app(settings), host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
