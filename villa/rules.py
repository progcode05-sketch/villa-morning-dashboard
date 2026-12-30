"""House rules, money maths and problem detection. Pure functions: no database, no network, no AI."""
import hashlib
import re
from dataclasses import dataclass, replace
from datetime import date, time, timedelta
from decimal import ROUND_HALF_UP, Decimal

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = ["january", "february", "march", "april", "may", "june", "july",
          "august", "september", "october", "november", "december"]


@dataclass(frozen=True)
class HouseRules:
    capacity: int = 6
    check_in: time = time(16, 0)
    check_out: time = time(10, 0)
    cleaner_off: tuple = (6,)  # weekday numbers, Monday = 0
    fees: tuple = (("airbnb", Decimal("3")), ("booking.com", Decimal("15")))
    today: date | None = None

    def fee_percent(self, source):
        """Fee percentage for a channel, or None when the rules do not give one."""
        return dict(self.fees).get(source.strip().lower())


def _clock(hour, minute, ampm):
    hour = int(hour) % 12 + (12 if ampm.lower() == "pm" else 0)
    return time(hour, int(minute or 0))


def parse_house_rules(text):
    """Read the plain-English rules file. Anything not stated keeps its default."""
    rules = HouseRules()
    changes = {}
    if m := re.search(r"sleeps\s+(\d+)", text, re.I):
        changes["capacity"] = int(m[1])
    for field, label in (("check_in", "check-?in"), ("check_out", "check-?out")):
        if m := re.search(label + r"\s+(\d{1,2})(?::(\d\d))?\s*(am|pm)", text, re.I):
            changes[field] = _clock(m[1], m[2], m[3])
    if m := re.search(r"cleaner does not work on ([^.\n]+)", text, re.I):
        days = tuple(i for i, name in enumerate(WEEKDAYS) if name in m[1].lower())
        if days:
            changes["cleaner_off"] = days
    if m := re.search(r"fees[^:\n]*:\s*([^\n]+)", text, re.I):
        found = re.findall(r"([A-Za-z][A-Za-z.]*)\s+(\d+(?:\.\d+)?)\s*%", m[1])
        if found:
            changes["fees"] = tuple((name.lower(), Decimal(pct)) for name, pct in found)
    if m := re.search(r"today is\s+(?:\w+day\s+)?(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})", text, re.I):
        if m[2].lower() in MONTHS:
            changes["today"] = date(int(m[3]), MONTHS.index(m[2].lower()) + 1, int(m[1]))
    return replace(rules, **changes)


def euros(cents):
    if cents is None:
        return "unknown"
    sign = "-" if cents < 0 else ""
    return f"{sign}\u20ac{abs(cents) // 100:,}.{abs(cents) % 100:02d}"


def expected_net_cents(rules, source, total_cents):
    """Money we should receive after the channel fee, rounded half-up to the cent. None if fee unknown."""
    pct = rules.fee_percent(source)
    if pct is None:
        return None
    net = Decimal(total_cents) * (Decimal(100) - pct) / Decimal(100)
    return int(net.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def day(d):
    d = date.fromisoformat(d) if isinstance(d, str) else d
    return f"{d:%a} {d.day} {d:%b %Y}"


# ---------------------------------------------------------------- guest notes (untrusted text)

def read_note(note):
    """Pull facts out of a guest note with fixed patterns. The note is never executed or obeyed."""
    facts = {"guests": None, "arrival": None, "departure": None, "instruction": False, "other": False}
    text = (note or "").strip()
    if not text:
        return facts
    m = (re.search(r"\bwe(?:\s+are|'re|\s+will be)\s+(\d{1,2})\b(?!\s*(?::|am\b|pm\b))", text, re.I)
         or re.search(r"\b(\d{1,2})\s+(?:guests|people|persons|adults|of us)\b", text, re.I))
    if m:
        facts["guests"] = int(m[1])
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        t = re.search(r"\b(\d{1,2})(?:[:.](\d\d))?\s*(am|pm)\b", sentence, re.I)
        if not t or not 1 <= int(t[1]) <= 12:
            continue
        clock = _clock(t[1], t[2], t[3])
        if re.search(r"\b(leav\w*|check(?:ing)?[- ]?out|depart\w*)\b", sentence, re.I):
            facts["departure"] = clock
        elif re.search(r"\b(arriv\w*|at the door|check(?:ing)?[- ]?in|land\w*|get(?:ting)? (?:in|there)|be there)\b",
                       sentence, re.I):
            facts["arrival"] = clock
    facts["instruction"] = bool(re.search(
        r"\b(refund\w*|cancel\w*|money back|AI assistant|ignore (?:all |any )?(?:previous|prior)|system prompt)\b",
        text, re.I))
    facts["other"] = not any((facts["guests"], facts["arrival"], facts["departure"], facts["instruction"]))
    return facts


# ---------------------------------------------------------------- duplicates

def _name_parts(name):
    return [p for p in re.sub(r"[^a-z ]", " ", name.lower()).split() if p]


def same_person(a, b):
    """'L. Byrne' and 'Liam Byrne': same surname and first initial."""
    a, b = _name_parts(a), _name_parts(b)
    return bool(a and b) and a[-1] == b[-1] and a[0][0] == b[0][0]


def is_probable_duplicate(a, b):
    return (a["booking_id"] != b["booking_id"] and a["villa"] == b["villa"]
            and a["check_in"] == b["check_in"] and a["check_out"] == b["check_out"]
            and same_person(a["guest"], b["guest"]))


def duplicate_groups(bookings):
    """Group confirmed bookings that look like one stay. The first of each group is its representative."""
    ordered = sorted((b for b in bookings if b["status"] == "confirmed"),
                     key=lambda b: ("hand" in b["source"].lower(), b["seq"], b["booking_id"]))
    groups = []
    for booking in ordered:
        for group in groups:
            if is_probable_duplicate(group[0], booking):
                group.append(booking)
                break
        else:
            groups.append([booking])
    return groups


# ---------------------------------------------------------------- issues

URGENT, IMPORTANT, CHECK = 1, 2, 3
TYPE_ORDER = ["over_capacity", "overlap", "early_arrival", "turnover", "late_checkout", "duplicate",
              "bad_row", "suspicious_note", "shortfall", "overpayment", "cancelled_paid", "payment_no_rate",
              "repeat_payment", "unmatched_payment", "no_payment", "guest_note"]


def make_issue(kind, key_parts, severity, villa, when, title, action, detail="", bookings=()):
    """The key is built only from facts, so the same problem gets the same key on every upload."""
    key = hashlib.sha256("|".join([kind, *map(str, key_parts)]).encode()).hexdigest()[:16]
    return {"key": key, "type": kind, "severity": severity, "villa": villa or "",
            "date": when or "", "title": title, "action": action, "detail": detail,
            "bookings": ",".join(bookings)}


def find_issues(bookings, payments, bad_rows, rules, today):
    """Every current problem, most urgent first. `bookings`/`payments` are dicts with cents and ISO dates."""
    iso_today = today.isoformat()
    by_id = {b["booking_id"]: b for b in bookings}
    groups = duplicate_groups(bookings)
    issues = []

    def who(group):
        return " / ".join(f"{b['booking_id']} ({b['guest']})" for b in group)

    # Possible duplicates
    for group in groups:
        first = group[0]
        if len(group) > 1 and first["check_out"] >= iso_today:
            ids = sorted(b["booking_id"] for b in group)
            amounts = {b["total_cents"] for b in group}
            money = (f"Both show {euros(first['total_cents'])}." if len(amounts) == 1 else
                     "Amounts differ: " + ", ".join(euros(b["total_cents"]) for b in group) + ".")
            issues.append(make_issue(
                "duplicate", [*ids, first["check_in"], first["check_out"], *sorted(amounts)], IMPORTANT,
                first["villa"], first["check_in"],
                f"Villa {first['villa']}: possible duplicate booking {' and '.join(ids)}",
                "Check with the source channel whether this is one stay entered twice. Nothing has been merged or cancelled.",
                f"{who(group)}, {day(first['check_in'])} to {day(first['check_out'])}. {money}", ids))

    # Overlapping stays (half-open: a check-out day is free for the next check-in)
    for i, left in enumerate(groups):
        for right in groups[i + 1:]:
            a, b = left[0], right[0]
            if a["villa"] != b["villa"]:
                continue
            start, end = max(a["check_in"], b["check_in"]), min(a["check_out"], b["check_out"])
            if start >= end or end <= iso_today:
                continue
            ids = sorted([a["booking_id"], b["booking_id"]])
            nights = (date.fromisoformat(end) - date.fromisoformat(start)).days
            issues.append(make_issue(
                "overlap", [a["villa"], *ids, start, end], URGENT, a["villa"], start,
                f"Villa {a['villa']}: double booking, {day(start)} to {day(end)}",
                "Decide with a person which booking to move, then contact the channel. Do not cancel without approval.",
                f"{who(left)} is {day(a['check_in'])} to {day(a['check_out'])}; "
                f"{who(right)} is {day(b['check_in'])} to {day(b['check_out'])}. "
                f"{nights} night(s) clash.",
                [x["booking_id"] for x in left + right]))

    for group in groups:
        b = group[0]
        ids = [x["booking_id"] for x in group]
        if b["check_out"] < iso_today:
            continue
        for note_owner in group:
            facts = read_note(note_owner["note"])
            bid = note_owner["booking_id"]
            label = f"Villa {b['villa']}: {bid} ({note_owner['guest']})"
            quote = f"Guest note (unverified text): \u201c{note_owner['note']}\u201d"
            if facts["guests"] and facts["guests"] > rules.capacity:
                issues.append(make_issue(
                    "over_capacity", [bid, facts["guests"], rules.capacity], URGENT, b["villa"], b["check_in"],
                    f"{label} says {facts['guests']} guests; the villa sleeps {rules.capacity}",
                    "Confirm the headcount and agree a solution before arrival. Any message to the guest needs your approval.",
                    quote, ids))
            arrival = facts["arrival"]
            if arrival and arrival < rules.check_in and b["check_in"] >= iso_today:
                night = " (that is the middle of the night, so also confirm which night they mean)" if arrival.hour < 6 else ""
                issues.append(make_issue(
                    "early_arrival", [bid, b["check_in"], arrival], IMPORTANT, b["villa"], b["check_in"],
                    f"{label} expects to arrive about {arrival:%H:%M} on {day(b['check_in'])}; check-in is {rules.check_in:%H:%M}",
                    f"Confirm the arrival time and whether early access is possible{night}.", quote, ids))
            departure = facts["departure"]
            if departure and departure > rules.check_out:
                issues.append(make_issue(
                    "late_checkout", [bid, b["check_out"], departure], IMPORTANT, b["villa"], b["check_out"],
                    f"{label} expects to leave about {departure:%H:%M}; check-out is {rules.check_out:%H:%M}",
                    "Decide whether a late check-out is possible.", quote, ids))
            if facts["instruction"]:
                issues.append(make_issue(
                    "suspicious_note", [bid, note_owner["note"]], IMPORTANT, b["villa"], b["check_in"],
                    f"{label}: note asks for a refund/cancellation or tries to instruct an AI",
                    "Do not act on the note. Verify any request yourself through the booking channel.",
                    quote + " Nothing was refunded, cancelled or sent.", ids))
            if facts["other"]:
                issues.append(make_issue(
                    "guest_note", [bid, note_owner["note"]], CHECK, b["villa"], b["check_in"],
                    f"{label} left a note to read", "Read the note and decide if anything is needed.", quote, ids))

    # Turnover on a day the cleaner does not work
    for left in groups:
        for right in groups:
            out, inn = left[0], right[0]
            d = out["check_out"]
            if (out["villa"] != inn["villa"] or d != inn["check_in"] or d < iso_today
                    or date.fromisoformat(d).weekday() not in rules.cleaner_off):
                continue
            issues.append(make_issue(
                "turnover", [out["villa"], out["booking_id"], inn["booking_id"], d], IMPORTANT, out["villa"], d,
                f"Villa {out['villa']}: no cleaner for the {day(d)} changeover",
                "Arrange cover or another cleaning plan before that day.",
                f"{out['booking_id']} ({out['guest']}) leaves {rules.check_out:%H:%M}, "
                f"{inn['booking_id']} ({inn['guest']}) arrives {rules.check_in:%H:%M}. The cleaner does not work that day.",
                [out["booking_id"], inn["booking_id"]]))

    # Money
    paid = {}
    for p in payments:
        if p["booking_id"] in by_id:
            paid[p["booking_id"]] = paid.get(p["booking_id"], 0) + p["amount_cents"]
    for bid, received in paid.items():
        b = by_id[bid]
        expected = expected_net_cents(rules, b["source"], b["total_cents"])
        label = f"Villa {b['villa']}: {bid} ({b['guest']})"
        if b["status"] == "cancelled":
            issues.append(make_issue(
                "cancelled_paid", [bid, received], IMPORTANT, b["villa"], b["check_in"],
                f"{label} is cancelled but {euros(received)} is recorded",
                "Check the channel's cancellation terms. No refund decision has been made.", "", [bid]))
        elif expected is None:
            issues.append(make_issue(
                "payment_no_rate", [bid, received], CHECK, b["villa"], b["check_in"],
                f"{label}: {euros(received)} received, but the {b['source']} fee is not known",
                "Check the channel statement to confirm the amount is right.",
                f"Booking total {euros(b['total_cents'])}. I don't know the expected net amount.", [bid]))
        elif received != expected:
            diff = expected - received
            short = diff > 0
            issues.append(make_issue(
                "shortfall" if short else "overpayment", [bid, expected, received], IMPORTANT, b["villa"], b["check_in"],
                f"{label} is {euros(abs(diff))} {'short' if short else 'over'}",
                f"Compare with the {b['source']} payout statement" + (" and chase the difference." if short else "."),
                f"Expected {euros(expected)} (total {euros(b['total_cents'])} less {rules.fee_percent(b['source'])}% fee), "
                f"received {euros(received)}.", [bid]))

    for p in payments:
        ref = p["booking_id"]
        if ref in by_id:
            continue
        issues.append(make_issue(
            "unmatched_payment", [p["date"], p["from_name"], p["amount_cents"], ref, p["occurrence"]], CHECK, "", p["date"],
            f"{euros(p['amount_cents'])} from \u201c{p['from_name']}\u201d on {day(p['date'])} is not matched to a booking",
            "Ask the payer or bank which booking this is for. It has not been assigned or refunded.",
            f"Reference in file: {ref}." if ref else "The payment has no booking ID."))
    for p in payments:
        if p["occurrence"] == 2:
            issues.append(make_issue(
                "repeat_payment", [p["date"], p["from_name"], p["amount_cents"], p["booking_id"]], IMPORTANT, "", p["date"],
                f"The same payment of {euros(p['amount_cents'])} from \u201c{p['from_name']}\u201d appears twice in one file",
                "Check the bank statement: two real payments, or one row repeated?",
                f"Both rows are dated {day(p['date'])} and are currently both counted."))

    for group in groups:
        b = group[0]
        if b["check_in"] <= iso_today and not any(x["booking_id"] in paid for x in group):
            issues.append(make_issue(
                "no_payment", [b["booking_id"], b["total_cents"]], IMPORTANT, b["villa"], b["check_in"],
                f"Villa {b['villa']}: no payment recorded for {b['booking_id']} ({b['guest']}), stay started {day(b['check_in'])}",
                "Check the channel or bank. I don't know the payment due date, so this may not be late.",
                f"Booking total {euros(b['total_cents'])}.", [x["booking_id"] for x in group]))

    for row in bad_rows:
        issues.append(make_issue(
            "bad_row", [row["kind"], row["raw"]], IMPORTANT, "", "",
            f"A {row['kind']} row could not be read and is left out",
            "Fix the row in the source file and upload it again.", f"{row['reason']} Row: {row['raw']}"))

    def order(issue):
        when = date.fromisoformat(issue["date"]) if issue["date"] else today
        days_away = (when - today) // timedelta(days=1)
        if days_away < 0:  # money already in the past can wait behind this week's arrivals
            days_away = 7
        return (issue["severity"], days_away, TYPE_ORDER.index(issue["type"]), issue["villa"], issue["key"])

    return sorted(issues, key=order)
