"""SQLite storage and CSV import. Re-uploading a file changes nothing."""
import csv
import hashlib
import io
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from . import rules as R

BOOKING_COLS = ["booking_id", "source", "villa", "guest", "check_in", "check_out", "total_eur", "status", "guest_note"]
PAYMENT_COLS = ["date", "from", "amount_eur", "booking_id"]
VILLAS = ("A", "B", "C")

SCHEMA = """
CREATE TABLE IF NOT EXISTS bookings(booking_id TEXT PRIMARY KEY, source TEXT, villa TEXT, guest TEXT,
  check_in TEXT, check_out TEXT, total_cents INTEGER, status TEXT, note TEXT, seq INTEGER, file TEXT);
CREATE TABLE IF NOT EXISTS payments(date TEXT, from_name TEXT, amount_cents INTEGER, booking_id TEXT,
  occurrence INTEGER, file TEXT, UNIQUE(date, from_name, amount_cents, booking_id, occurrence));
CREATE TABLE IF NOT EXISTS imports(sha TEXT PRIMARY KEY, filename TEXT, kind TEXT, summary TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS bad_rows(kind TEXT, raw TEXT, ref TEXT, reason TEXT, file TEXT, UNIQUE(kind, raw));
CREATE TABLE IF NOT EXISTS issues(key TEXT PRIMARY KEY, type TEXT, severity INTEGER, villa TEXT, date TEXT,
  title TEXT, action TEXT, detail TEXT, bookings TEXT, rank INTEGER, active INTEGER,
  status TEXT DEFAULT 'OPEN', first_seen TEXT, done_at TEXT);
CREATE TABLE IF NOT EXISTS audit(at TEXT, event TEXT, key TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS outbox(id INTEGER PRIMARY KEY, kind TEXT, business_date TEXT, subject TEXT,
  html TEXT, text TEXT, status TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS sent(kind TEXT, business_date TEXT, at TEXT, UNIQUE(kind, business_date));
CREATE TABLE IF NOT EXISTS settings(name TEXT PRIMARY KEY, value TEXT);
"""


class ImportError_(ValueError):
    """A file that cannot be imported at all. The message is shown to the manager."""


def now():
    return datetime.now().isoformat(timespec="seconds")


def cents(text):
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise ValueError(f"'{text}' is not an amount.") from None
    if not value.is_finite() or value < 0 or value != value.quantize(Decimal("0.01")):
        raise ValueError(f"'{text}' must be a positive amount with at most 2 decimals.")
    return int(value * 100)


def iso(text):
    try:
        if len(text) != 10:
            raise ValueError
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise ValueError(f"'{text}' is not a real date in YYYY-MM-DD form.") from None


def parse_booking(row):
    for col in BOOKING_COLS[:-1]:
        if not row[col]:
            raise ValueError(f"'{col}' is empty.")
    villa, status = row["villa"].upper(), row["status"].lower()
    if villa not in VILLAS:
        raise ValueError(f"Villa '{row['villa']}' is not A, B or C.")
    if status not in ("confirmed", "cancelled"):
        raise ValueError(f"Status '{row['status']}' is not confirmed or cancelled.")
    check_in, check_out = iso(row["check_in"]), iso(row["check_out"])
    if check_in >= check_out:
        raise ValueError("Check-out must be after check-in.")
    return {"booking_id": row["booking_id"], "source": row["source"], "villa": villa, "guest": row["guest"],
            "check_in": check_in, "check_out": check_out, "total_cents": cents(row["total_eur"]),
            "status": status, "note": row["guest_note"]}


def parse_payment(row):
    for col in PAYMENT_COLS[:-1]:
        if not row[col]:
            raise ValueError(f"'{col}' is empty.")
    return {"date": iso(row["date"]), "from_name": row["from"], "amount_cents": cents(row["amount_eur"]),
            "booking_id": row["booking_id"]}


class Store:
    def __init__(self, path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def db(self):
        """One transaction: everything inside commits together or not at all."""
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    # ------------------------------------------------------------ settings

    def get(self, name, default=None):
        with self.db() as db:
            row = db.execute("SELECT value FROM settings WHERE name=?", (name,)).fetchone()
        return row["value"] if row else default

    def put(self, db, name, value):
        db.execute("INSERT INTO settings VALUES(?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value",
                   (name, value))

    def rules(self):
        return R.parse_house_rules(self.get("house_rules", ""))

    def today(self):
        if os.environ.get("BUSINESS_DATE", "").lower() == "auto":  # live use: follow the computer clock
            return date.today()
        stored = self.get("business_date")
        if stored:
            return date.fromisoformat(stored)
        return self.rules().today or date.today()

    def set_today(self, text):
        value = iso(text.strip())
        with self.db() as db:
            self.put(db, "business_date", value)
        self.refresh()

    # ------------------------------------------------------------ import

    def upload(self, files):
        """files: list of (filename, bytes). All files are checked first, then applied in one transaction."""
        parsed = [self._parse(name, data) for name, data in files]
        results = []
        with self.db() as db:
            for item in parsed:
                results.append(self._apply(db, item))
        self.refresh()
        return results

    def _parse(self, filename, data):
        sha = hashlib.sha256(data).hexdigest()
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ImportError_(f"{filename}: not a UTF-8 text file. Nothing was imported.") from None
        first = text.lstrip().split("\n", 1)[0].strip().lower()
        if filename.lower().endswith(".txt") and "sleeps" in text.lower():
            return {"kind": "house rules", "filename": filename, "sha": sha, "text": text}
        reader = csv.reader(io.StringIO(text.lstrip()), skipinitialspace=True, strict=True)
        try:
            rows = [r for r in reader if any(c.strip() for c in r)]
        except csv.Error as error:
            raise ImportError_(f"{filename}: the CSV is broken ({error}). Nothing was imported.") from None
        header = [c.strip().lower() for c in rows[0]] if rows else []
        for kind, cols, parse in (("bookings", BOOKING_COLS, parse_booking), ("payments", PAYMENT_COLS, parse_payment)):
            if header == cols:
                break
        else:
            raise ImportError_(f"{filename}: unrecognised columns '{first[:80]}'. Expected the bookings or payments "
                               "header. Nothing was imported.")
        good, bad, seen = [], [], {}
        for number, raw in enumerate(rows[1:], start=2):
            line = ",".join(raw)
            ref = raw[0].strip() if kind == "bookings" else ""
            try:
                if len(raw) != len(cols):
                    raise ValueError(f"Expected {len(cols)} columns, found {len(raw)}.")
                item = parse({col: value.strip() for col, value in zip(cols, raw)})
                if kind == "bookings":
                    if item["booking_id"] in seen:
                        if seen[item["booking_id"]] != item:
                            raise ValueError(f"Booking ID {item['booking_id']} appears twice with different details; "
                                             "the first row was kept.")
                        continue
                    seen[item["booking_id"]] = item
                else:
                    key = (item["date"], item["from_name"], item["amount_cents"], item["booking_id"])
                    seen[key] = item["occurrence"] = seen.get(key, 0) + 1
                good.append(item)
            except ValueError as error:
                bad.append({"raw": line, "ref": ref, "reason": f"Line {number}: {error}"})
        if not good:
            why = bad[0]["reason"] if bad else "There are no data rows."
            raise ImportError_(f"{filename}: no usable rows. {why} Nothing was imported.")
        return {"kind": kind, "filename": filename, "sha": sha, "rows": good, "bad": bad}

    def _apply(self, db, item):
        name, kind = item["filename"], item["kind"]
        if db.execute("SELECT 1 FROM imports WHERE sha=?", (item["sha"],)).fetchone():
            return {"file": name, "kind": kind, "message": "Already imported (identical content). Nothing changed."}
        counts = {"new": 0, "updated": 0, "unchanged": 0, "rejected": len(item.get("bad", []))}
        if kind == "house rules":
            self.put(db, "house_rules", item["text"])
            stated = R.parse_house_rules(item["text"]).today
            if stated:
                self.put(db, "business_date", stated.isoformat())
            summary = "House rules loaded."
        elif kind == "bookings":
            fields = ["source", "villa", "guest", "check_in", "check_out", "total_cents", "status", "note"]
            seq = db.execute("SELECT COALESCE(MAX(seq),0) FROM bookings").fetchone()[0]
            for row in item["rows"]:
                old = db.execute("SELECT * FROM bookings WHERE booking_id=?", (row["booking_id"],)).fetchone()
                if old is None:
                    seq += 1
                    db.execute("INSERT INTO bookings VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                               (row["booking_id"], *(row[f] for f in fields), seq, name))
                    counts["new"] += 1
                    continue
                changed = [f"{f}: {old[f]} -> {row[f]}" for f in fields if old[f] != row[f]]
                db.execute(f"UPDATE bookings SET {','.join(f + '=?' for f in fields)}, file=? WHERE booking_id=?",
                           (*(row[f] for f in fields), name, row["booking_id"]))
                if changed:
                    counts["updated"] += 1
                    db.execute("INSERT INTO audit VALUES(?,?,?,?)",
                               (now(), "booking updated", row["booking_id"], "; ".join(changed)))
                else:
                    counts["unchanged"] += 1
        else:
            for row in item["rows"]:
                cursor = db.execute("INSERT OR IGNORE INTO payments VALUES(?,?,?,?,?,?)",
                                    (row["date"], row["from_name"], row["amount_cents"], row["booking_id"],
                                     row["occurrence"], name))
                counts["new" if cursor.rowcount else "unchanged"] += 1
        for bad in item.get("bad", []):
            db.execute("INSERT OR IGNORE INTO bad_rows VALUES(?,?,?,?,?)",
                       (kind, bad["raw"], bad["ref"], bad["reason"], name))
        if kind != "house rules":
            summary = ", ".join(f"{v} {k}" for k, v in counts.items())
        db.execute("INSERT INTO imports VALUES(?,?,?,?,?)", (item["sha"], name, kind, summary, now()))
        return {"file": name, "kind": kind, "message": summary, **counts,
                "errors": [b["reason"] for b in item.get("bad", [])]}

    # ------------------------------------------------------------ reads

    def rows(self, sql, args=()):
        with self.db() as db:
            return [dict(r) for r in db.execute(sql, args)]

    def bookings(self):
        return self.rows("SELECT * FROM bookings ORDER BY check_in, villa, booking_id")

    def payments(self):
        return self.rows("SELECT * FROM payments ORDER BY date, from_name")

    # ------------------------------------------------------------ issues

    def refresh(self):
        """Recompute problems. Existing ones keep their OPEN/DONE state."""
        rules, today = self.rules(), self.today()
        bookings, payments = self.bookings(), self.payments()
        known = {b["booking_id"] for b in bookings}
        bad = [r for r in self.rows("SELECT * FROM bad_rows") if not r["ref"] or r["ref"] not in known]
        found = R.find_issues(bookings, payments, bad, rules, today)
        with self.db() as db:
            db.execute("UPDATE issues SET active=0")
            for rank, i in enumerate(found):
                db.execute(
                    "INSERT INTO issues(key,type,severity,villa,date,title,action,detail,bookings,rank,active,first_seen)"
                    " VALUES(:key,:type,:severity,:villa,:date,:title,:action,:detail,:bookings,:rank,1,:seen)"
                    " ON CONFLICT(key) DO UPDATE SET severity=excluded.severity, date=excluded.date,"
                    " title=excluded.title, action=excluded.action, detail=excluded.detail,"
                    " bookings=excluded.bookings, rank=excluded.rank, active=1",
                    {**i, "rank": rank, "seen": now()})

    def issues(self, status="OPEN"):
        """OPEN = current problems not yet ticked. DONE = everything a person ticked, even if now resolved."""
        if status == "OPEN":
            return self.rows("SELECT * FROM issues WHERE status='OPEN' AND active=1 ORDER BY rank")
        return self.rows("SELECT * FROM issues WHERE status='DONE' ORDER BY done_at DESC")

    def issue(self, key):
        found = self.rows("SELECT * FROM issues WHERE key=?", (key,))
        return found[0] if found else None

    def set_status(self, key, status):
        """Only called from a person's button click."""
        if status not in ("OPEN", "DONE"):
            raise ValueError("Unknown status.")
        with self.db() as db:
            cursor = db.execute("UPDATE issues SET status=?, done_at=? WHERE key=? AND status<>?",
                                (status, now() if status == "DONE" else None, key, status))
            if cursor.rowcount:
                db.execute("INSERT INTO audit VALUES(?,?,?,?)", (now(), f"marked {status}", key, "by manager"))
        return bool(cursor.rowcount)

    # ------------------------------------------------------------ money

    def money(self):
        """One row per booking, plus totals. Unknown values stay None and are never shown as zero."""
        rules = self.rules()
        bookings, payments = self.bookings(), self.payments()
        paid = {}
        for p in payments:
            paid.setdefault(p["booking_id"], []).append(p["amount_cents"])
        dup = {}
        for group in R.duplicate_groups(bookings):
            for extra in group[1:]:
                dup[extra["booking_id"]] = group[0]["booking_id"]
        rows = []
        for b in bookings:
            bid = b["booking_id"]
            received = sum(paid[bid]) if bid in paid else None
            expected = None if b["status"] == "cancelled" else R.expected_net_cents(rules, b["source"], b["total_cents"])
            delta = received - expected if received is not None and expected is not None else None
            if b["status"] == "cancelled":
                state = "Cancelled" + (" - payment recorded, review" if received else "")
            elif bid in dup:
                state = f"Possible duplicate of {dup[bid]} - review"
            elif received is None:
                state = "No payment recorded"
            elif expected is None:
                state = "Paid - fee unknown, cannot check"
            elif delta == 0:
                state = "Reconciled"
            else:
                state = f"Short {R.euros(-delta)}" if delta < 0 else f"Over {R.euros(delta)}"
            rows.append({**b, "fee": rules.fee_percent(b["source"]), "expected": expected,
                         "paid": received, "delta": delta, "state": state})
        known = {b["booking_id"] for b in bookings}
        linked = [r for r in rows if r["paid"] is not None and r["expected"] is not None]
        totals = {
            "received": sum(p["amount_cents"] for p in payments),
            "linked": sum(p["amount_cents"] for p in payments if p["booking_id"] in known),
            "unmatched": sum(p["amount_cents"] for p in payments if p["booking_id"] not in known),
            "unmatched_count": sum(1 for p in payments if p["booking_id"] not in known),
            "expected_on_paid": sum(r["expected"] for r in linked),
            "shortfall": sum(-r["delta"] for r in linked if r["delta"] < 0),
        }
        return rows, totals

    def export_state(self):
        return json.dumps({"imports": self.rows("SELECT filename, kind, summary FROM imports"),
                           "open": len(self.issues("OPEN")), "done": len(self.issues("DONE"))})
