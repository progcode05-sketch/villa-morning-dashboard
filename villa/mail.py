"""Morning and 2 pm emails: build, save a copy, and (only if asked) send to yourself."""
import os
import smtplib
import ssl
from datetime import date, timedelta
from email.message import EmailMessage
from html import escape
from pathlib import Path

from . import rules as R
from .store import now

KINDS = {"morning": "08:00", "afternoon": "14:00"}
LEVEL = {1: "URGENT", 2: "IMPORTANT", 3: "CHECK"}


def render(store, kind, base_url):
    """Always built from the current database, so the 2 pm email only has what is still open."""
    store.refresh()
    today = store.today()
    issues = store.issues("OPEN")
    title = "Morning list" if kind == "morning" else "2 pm: still open"
    subject = f"Villas {title.lower()} - {R.day(today)}: {len(issues)} to do"
    soon = [b for b in store.bookings() if b["status"] == "confirmed"
            and today.isoformat() <= b["check_in"] <= (today + timedelta(7)).isoformat()]
    _, totals = store.money()

    clock = KINDS[kind] if today == date.today() else f"simulated {KINDS[kind]}"
    lines = [f"{title} - {R.day(today)} ({clock})", ""]
    parts = [f"<div style='font-family:Arial,sans-serif;max-width:640px;margin:auto;color:#1c2321'>",
             f"<h2 style='margin-bottom:4px'>{escape(title)}</h2><p style='color:#666;margin-top:0'>"
             f"{escape(R.day(today))}, {clock}</p>"]
    if not issues:
        lines.append("All clear: nothing is open." if store.bookings() else "No data has been uploaded.")
        parts.append(f"<p><b>{escape(lines[-1])}</b></p>")
    for number, i in enumerate(issues, 1):
        link = f"{base_url}/issue?key={i['key']}"
        lines += [f"{number}. [{LEVEL[i['severity']]}] {i['title']}", f"   Do: {i['action']}",
                  *([f"   {i['detail']}"] if i["detail"] else []), f"   Mark done: {link}", ""]
        parts.append(
            "<div style='border:1px solid #ddd;border-radius:8px;padding:12px;margin:10px 0'>"
            f"<b style='color:{'#b3261e' if i['severity'] == 1 else '#8a5a00' if i['severity'] == 2 else '#555'}'>"
            f"{LEVEL[i['severity']]}</b> &nbsp;<b>{escape(i['title'])}</b>"
            f"<p style='margin:6px 0'>{escape(i['action'])}</p>"
            f"<p style='margin:6px 0;color:#666;font-size:13px'>{escape(i['detail'])}</p>"
            f"<a href='{escape(link)}' style='background:#1f6f50;color:#fff;padding:7px 16px;border-radius:6px;"
            "text-decoration:none;display:inline-block'>&#10003; Done</a></div>")
    if kind == "morning" and store.bookings():
        arrivals = [f"{R.day(b['check_in'])}: Villa {b['villa']}, {b['guest']} ({b['booking_id']})" for b in soon]
        arrivals = arrivals or ["No arrivals in the next 7 days."]
        money = (f"Received {R.euros(totals['received'])}; shortfall on paid bookings {R.euros(totals['shortfall'])}; "
                 f"unmatched {R.euros(totals['unmatched'])}.")
        lines += ["Arrivals, next 7 days:", *[f"- {a}" for a in arrivals], "", "Money:", money, ""]
        parts.append("<h3>Arrivals, next 7 days</h3><ul>" + "".join(f"<li>{escape(a)}</li>" for a in arrivals)
                     + f"</ul><h3>Money</h3><p>{escape(money)}</p>")
    foot = ("Done opens a confirm page on the computer running the dashboard. Nothing is refunded, cancelled or "
            "sent to guests automatically.")
    lines.append(foot)
    parts.append(f"<p style='color:#777;font-size:12px'>{escape(foot)}</p></div>")
    return subject, "\n".join(parts), "\n".join(lines)


def smtp_ready():
    return all(os.environ.get(k) for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "SELF_EMAIL"))


def send_to_self(subject, html, text, smtp_factory=smtplib.SMTP):
    """The only send path. The recipient comes from .env and nowhere else: no form, file or AI can set it."""
    me = os.environ["SELF_EMAIL"].strip()
    if me.count("@") != 1 or any(c in me for c in " ,;<>\r\n"):
        raise ValueError("SELF_EMAIL must be exactly one email address.")
    message = EmailMessage()
    message["From"] = os.environ["SMTP_USER"]
    message["To"] = me
    message["Subject"] = subject
    message.set_content(text)
    message.add_alternative(html, subtype="html")
    with smtp_factory(os.environ["SMTP_HOST"], int(os.environ.get("SMTP_PORT", "587")), timeout=30) as server:
        server.starttls(context=ssl.create_default_context())
        server.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
        server.send_message(message, from_addr=os.environ["SMTP_USER"], to_addrs=[me])


def as_eml(store, kind, base_url):
    """The email as a .eml file. Downloading it sends nothing."""
    subject, html, text = render(store, kind, base_url)
    message = EmailMessage()
    if os.environ.get("SELF_EMAIL"):
        message["To"] = os.environ["SELF_EMAIL"].strip()
    message["Subject"] = subject
    message["X-Unsent"] = "1"
    message.set_content(text)
    message.add_alternative(html, subtype="html")
    return message.as_bytes()


def produce(store, kind, base_url, out_dir, send=False, smtp_factory=smtplib.SMTP):
    """Build the email, save it to the outbox, and optionally send it once per business date."""
    if kind not in KINDS:
        raise ValueError("Unknown email kind.")
    subject, html, text = render(store, kind, base_url)
    day = store.today().isoformat()
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{kind}.html").write_text(f"<!doctype html><meta charset='utf-8'><title>{escape(subject)}</title>{html}",
                                      encoding="utf-8")
    (out / f"{kind}.txt").write_text(f"Subject: {subject}\n\n{text}\n", encoding="utf-8")
    status, message = "preview (not sent)", "Preview saved. Nothing was sent."
    if send:
        if not smtp_ready():
            message = "Not sent: email is not set up in .env. A preview was saved."
        else:
            with store.db() as db:  # claim the slot first so two clicks cannot send twice
                claimed = db.execute("INSERT OR IGNORE INTO sent VALUES(?,?,?)", (kind, day, now())).rowcount
            if not claimed:
                return f"The {kind} email for {day} was already sent. Not sent again."
            try:
                send_to_self(subject, html, text, smtp_factory)
                status, message = "sent to self", "Sent to your own address."
            except Exception as error:  # never show server replies, which can echo credentials
                with store.db() as db:
                    db.execute("DELETE FROM sent WHERE kind=? AND business_date=?", (kind, day))
                status = "send failed"
                message = f"Send failed ({type(error).__name__}). Check the SMTP settings in .env."
    with store.db() as db:
        db.execute("INSERT INTO outbox(kind,business_date,subject,html,text,status,created_at) VALUES(?,?,?,?,?,?,?)",
                   (kind, day, subject, html, text, status, now()))
    return message
