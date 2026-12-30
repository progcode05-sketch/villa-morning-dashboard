"""Rebuild outputs/morning.* and outputs/afternoon.* from the Day 1 files, in a throwaway database.

Morning: everything open. Then one problem (the early arrival) is ticked, and the 2 pm email is built.
Nothing is sent.
"""
import tempfile
from pathlib import Path

from villa import mail
from villa.store import Store

ROOT = Path(__file__).resolve().parent

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    store = Store(Path(tmp) / "sample.db")
    store.upload([(name, (ROOT / "data" / name).read_bytes())
                  for name in ("house_rules.txt", "bookings_day1.csv", "payments_day1.csv")])
    for kind in ("morning", "afternoon"):
        print(kind, "-", mail.produce(store, kind, "http://127.0.0.1:8765", ROOT / "outputs"))
        if kind == "morning":
            ticked = next(i for i in store.issues() if i["type"] == "early_arrival")
            store.set_status(ticked["key"], "DONE")
            print("ticked:", ticked["title"])
