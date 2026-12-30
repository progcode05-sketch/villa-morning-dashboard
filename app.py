"""Run the villa dashboard:  py app.py   (options: --port, --db, --reset)"""
import argparse
import os
from pathlib import Path

from villa.store import Store
from villa.web import App, serve

ROOT = Path(__file__).resolve().parent


def load_env(path):
    """Minimal .env reader. Real environment variables win."""
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            name, sep, value = line.strip().partition("=")
            if sep and value.strip() and not name.startswith("#"):
                os.environ.setdefault(name.strip(), value.strip().strip("\"'"))


def main():
    load_env(ROOT / ".env")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8765")))
    parser.add_argument("--db", default=str(ROOT / "state" / "villas.db"))
    parser.add_argument("--reset", action="store_true", help="delete all stored data first")
    args = parser.parse_args()
    if args.reset:
        Path(args.db).unlink(missing_ok=True)
    store = Store(args.db)
    if not store.get("house_rules"):  # start with the rules that came with the task
        store.upload([("house_rules.txt", (ROOT / "data" / "house_rules.txt").read_bytes())])
    app = App(store, os.environ.get("BASE_URL") or f"http://127.0.0.1:{args.port}", ROOT / "outputs")
    try:
        serve(app, args.port, schedule=os.environ.get("SCHEDULER", "").lower() == "on")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
