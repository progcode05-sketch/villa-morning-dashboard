"""The dashboard: a small local web server with plain HTML forms (no JavaScript needed)."""
import threading
import time
from datetime import date, datetime
from email.parser import BytesParser
from email.policy import default as email_policy
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

from . import ask, mail
from . import rules as R
from .store import ImportError_

MAX_UPLOAD = 2_000_000
EXAMPLES = ["What needs attention in Villa A?", "What is the shortfall on BK-4410?", "Who is arriving next week?",
            "Who paid the unmatched 150 euros?", "What is the Vrbo fee?", "What is J. Novak's phone number?"]

CSS = """
:root{--ink:#1d2b25;--muted:#5f6d66;--line:#dbe1da;--bg:#f5f6f0;--card:#fff;--side:#173b2f;--side2:#2c5443;--green:#1f4d3a;--lime:#d9e8b8;--red:#b3261e;--amber:#8a5a00}
*{box-sizing:border-box}body{margin:0;font:15px/1.5 system-ui,Segoe UI,sans-serif;background:var(--bg);color:var(--ink);display:flex;min-height:100vh}
h1,h2,h3,.brand{font-family:Georgia,'Times New Roman',serif;font-weight:500}h1{font-size:40px;margin:4px 0 22px;line-height:1.1}
h2{font-size:25px;margin:32px 0 12px}h3{font-size:25px;margin:6px 0 8px}
aside{width:218px;flex:none;background:var(--side);color:#e4ece6;padding:28px 17px;display:flex;flex-direction:column;position:sticky;top:0;height:100vh;overflow-y:auto}
.brand{display:flex;gap:10px;align-items:center;font-size:26px;font-weight:700;color:#fff}
.logo{width:37px;height:37px;border-radius:9px;background:var(--lime);color:var(--side);display:grid;place-items:center;font-size:24px}
.section{font-size:11px;letter-spacing:.14em;font-weight:700;color:#a9bfb1;margin:52px 10px 18px;text-transform:uppercase}
nav a{display:flex;gap:13px;align-items:center;padding:12px 14px;border-radius:6px;color:#d5e0d8;text-decoration:none;font-weight:600;margin-bottom:3px}
nav a span{width:16px;text-align:center}nav a:hover,nav a.on{background:var(--side2);color:#fff}
.foot{margin-top:auto;border-top:1px solid #4a6b5a;padding:18px 9px 0;font-weight:600}.foot small{display:block;font-weight:400;color:#b7c9bd}
main{flex:1;min-width:0;padding:28px 41px 48px}
header{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;border-bottom:1px solid var(--line);padding-bottom:16px;margin-bottom:32px;color:var(--muted);font-size:13px}
.date{display:flex;gap:10px;align-items:center;background:#fafbf7;border:1px solid var(--line);border-radius:30px;padding:5px 6px 5px 14px}
.date input{border:0;background:transparent;padding:0;font-size:13px;color:var(--ink)}.date button{padding:3px 12px;border-radius:20px;font-size:12px}
.eyebrow{font-size:11px;letter-spacing:.14em;font-weight:700;color:#4f6b5c;text-transform:uppercase}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:20px;margin-bottom:12px}
.two{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:16px}.two .card{margin:0}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px}
.kpis .card{margin:0}.kpis b{display:block;font:500 30px Georgia,serif;margin:4px 0}.muted{color:var(--muted);font-size:13px}
.issue{display:flex;gap:16px;align-items:flex-start;border-left:5px solid var(--muted)}
.issue.s1{border-left-color:var(--red)}.issue.s2{border-left-color:var(--amber)}.issue>div{flex:1}
.tag{font-size:11px;font-weight:700;letter-spacing:.1em}.s1 .tag{color:var(--red)}.s2 .tag{color:var(--amber)}
button{font:inherit;font-weight:600;background:var(--green);color:#fff;border:1px solid var(--green);border-radius:6px;padding:8px 16px;cursor:pointer}
button.quiet{background:#fff;color:var(--green);border-color:#b7cbbd}
input{font:inherit;padding:8px 11px;border:1px solid var(--line);border-radius:6px;background:#fff}
a{color:var(--green)}
table{width:100%;border-collapse:collapse;font-size:14px}th,td{text-align:left;padding:10px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:11px;letter-spacing:.08em;color:var(--muted);text-transform:uppercase}.scroll{overflow-x:auto}.num{text-align:right;white-space:nowrap}
.bad{color:var(--red);font-weight:600}.flash{border-color:var(--green);background:#eaf3e6;white-space:pre-wrap}.answer{white-space:pre-wrap}
form{margin:0;display:inline}.row{display:flex;gap:10px;flex-wrap:wrap;align-items:center}
@media(max-width:760px){body{display:block}aside{width:auto;height:auto;position:static;padding:14px}.section,.foot{display:none}
nav{display:flex;flex-wrap:wrap;margin-top:12px}nav a{padding:7px 10px}main{padding:18px}h1{font-size:30px}}
"""

PAGES = {"/": ("Overview", "\u25eb"), "/reservations": ("Reservations", "\u25a4"), "/payments": ("Payments", "\u20ac"),
         "/ask": ("Ask the desk", "\u2727"), "/emails": ("Email briefings", "\u2709"), "/history": ("Run history", "\u25f7")}


def page(title, body):
    return (f"<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' "
            f"content='width=device-width,initial-scale=1'><title>{escape(title)}</title><style>{CSS}</style></head>"
            f"<body>{body}</body></html>")


def plain(title, body):
    return page(title, f"<main>{body}</main>")


def shell(app, path, eyebrow, heading, body, flash=""):
    """Sidebar, breadcrumb and business date around one page."""
    name = PAGES[path][0]
    today = app.store.today()
    links = "".join(f"<a href='{url}'{' class=on aria-current=page' if url == path else ''}><span>{icon}</span>"
                    f"{label}</a>" for url, (label, icon) in PAGES.items())
    message = f"<div class='card flash'>{escape(flash)}</div>" if flash else ""
    return page(f"{name} - Villa Desk",
        "<aside><div class='brand'><span class='logo'>\u2302</span>Villa Desk</div>"
        f"<div class='section'>Property operations</div><nav>{links}</nav>"
        "<div class='foot'>Villa portfolio<small>Villas A, B &amp; C</small></div></aside>"
        f"<main><header><div>Operations &nbsp;/&nbsp; {name}</div>"
        f"<form method='post' action='/date' class='date'><input type='hidden' name='back' value='{path}'>"
        f"<label for='date'>Business date</label><input id='date' type='date' name='date' value='{today.isoformat()}'>"
        "<button class='quiet'>Set</button></form></header>"
        f"<div class='eyebrow'>{eyebrow}</div><h1>{heading}</h1>{message}{body}</main>")


def button(action, label, fields, quiet=False):
    hidden = "".join(f"<input type='hidden' name='{escape(k)}' value='{escape(v)}'>" for k, v in fields.items())
    return (f"<form method='post' action='{action}'>{hidden}"
            f"<button{' class=quiet' if quiet else ''}>{escape(label)}</button></form>")


def issue_card(i, control):
    when = f" &middot; {escape(R.day(i['date']))}" if i["date"] else ""
    refs = f" &middot; {escape(i['bookings'].replace(',', ', '))}" if i["bookings"] else ""
    return (f"<div class='card issue s{i['severity']}'><div><span class='tag'>{mail.LEVEL[i['severity']]}</span>"
            f"<span class='muted'>{when}{refs}</span><br><b>{escape(i['title'])}</b><br>{escape(i['action'])}"
            f"<div class='muted'>{escape(i['detail'])}</div></div>{control}</div>")


def when_label(b, today):
    start, end = date.fromisoformat(b["check_in"]), date.fromisoformat(b["check_out"])
    if b["status"] == "cancelled":
        return "Cancelled"
    if end < today:
        return "Past"
    if start < today:
        return "Leaves today" if end == today else "Staying now"
    days = (start - today).days
    return "Arrives today" if days == 0 else "Arrives tomorrow" if days == 1 else f"In {days} days"


def empty(text):
    return f"<div class='card'>{text}</div>"


def overview(app):
    store = app.store
    today, issues = store.today(), store.issues("OPEN")
    bookings = store.bookings()
    _, totals = store.money()
    next7 = [b for b in bookings if b["status"] == "confirmed"
             and 0 <= (date.fromisoformat(b["check_in"]) - today).days <= 7]
    urgent = sum(1 for i in issues if i["severity"] == 1)
    cards = [("Open problems", len(issues), f"{urgent} urgent"),
             ("Arrivals, next 7 days", len(next7), "confirmed, incl. possible duplicates"),
             ("Money received", R.euros(totals["received"]), "all uploaded payments"),
             ("Shortfall", R.euros(totals["shortfall"]), "paid bookings with a known fee"),
             ("Unmatched payments", R.euros(totals["unmatched"]), f"{totals['unmatched_count']} payment(s)")]
    upload = ("<div class='card'><form method='post' action='/upload' enctype='multipart/form-data' class='row'>"
              "<b>Upload files</b><input type='file' name='files' multiple required accept='.csv,.txt'>"
              "<button>Upload</button><span class='muted'>bookings CSV, payments CSV, and house_rules.txt if it "
              "changed</span></form></div>")
    listed = "".join(issue_card(i, button("/done", "\u2713 Done", {"key": i["key"], "back": "/"})) for i in issues)
    listed = listed or empty("All clear: nothing is open." if bookings else "Upload files to begin.")
    stats = "<div class='kpis'>" + "".join(
        f"<div class='card'><span class='muted'>{label}</span><b>{value}</b><span class='muted'>{note}</span></div>"
        for label, value, note in cards) + "</div>"
    body = ("" if bookings else upload) + stats + (
        "<h2>Needs your attention</h2><p class='muted'>Sorted by urgency, then date.</p>") + listed
    done = store.issues("DONE")
    if done:
        body += f"<h2>Done ({len(done)})</h2>" + "".join(
            issue_card(i, f"<span class='muted'>{escape(i['done_at'])}</span>"
                       + button("/reopen", "Reopen", {"key": i["key"], "back": "/"}, quiet=True)) for i in done)
    if bookings:
        body += "<h2>New files</h2>" + upload
    return "Morning briefing", "What needs you today", body


def reservations(app):
    store = app.store
    today, bookings = store.today(), store.bookings()
    if not bookings:
        return "Stays", "Reservations", empty("Upload files on the Overview page to begin.")
    flagged = {bid for i in store.issues("OPEN") for bid in i["bookings"].split(",")}
    rows = "".join(
        f"<tr><td>{escape(when_label(b, today))}</td><td>Villa {escape(b['villa'])}</td><td>{escape(b['guest'])}"
        f"<div class='muted'>{escape(b['booking_id'])} &middot; {escape(b['source'])}</div></td>"
        f"<td>{escape(R.day(b['check_in']))}</td><td>{escape(R.day(b['check_out']))}</td>"
        f"<td>{(date.fromisoformat(b['check_out']) - date.fromisoformat(b['check_in'])).days}</td>"
        f"<td>{'<a class=bad href=/>See problems</a>' if b['booking_id'] in flagged else ''}</td></tr>"
        for b in sorted(bookings, key=lambda b: (b["check_out"] < today.isoformat(), b["check_in"], b["villa"])))
    return "Stays", "Reservations", ("<div class='card scroll'><table><tr><th>When</th><th>Villa</th><th>Guest</th>"
                                     f"<th>Check-in</th><th>Check-out</th><th>Nights</th><th></th></tr>{rows}</table></div>")


def payments(app):
    store = app.store
    money_rows, _ = store.money()
    if not money_rows and not store.payments():
        return "Reconciliation", "Payments", empty("Upload files on the Overview page to begin.")

    def cell(value):
        return R.euros(value) if value is not None else "<span class='muted'>unknown</span>"

    body = "".join(
        f"<tr><td>{escape(r['booking_id'])}<div class='muted'>{escape(r['guest'])} &middot; "
        f"{escape(r['source'])}</div></td><td class='num'>{R.euros(r['total_cents'])}</td>"
        f"<td class='num'>{str(r['fee']) + '%' if r['fee'] is not None else cell(None)}</td>"
        f"<td class='num'>{'&ndash;' if r['status'] == 'cancelled' else cell(r['expected'])}</td>"
        f"<td class='num'>{R.euros(r['paid']) if r['paid'] is not None else '&ndash;'}</td>"
        f"<td class='{'bad' if r['delta'] else ''}'>{escape(r['state'])}</td></tr>" for r in money_rows)
    known = {r["booking_id"] for r in money_rows}
    loose = "".join(
        f"<tr><td>{escape(p['booking_id'] or 'No booking ID')}<div class='muted'>{escape(p['from_name'])} &middot; "
        f"{escape(R.day(p['date']))}</div></td><td></td><td></td><td></td><td class='num'>"
        f"{R.euros(p['amount_cents'])}</td><td class='bad'>Unmatched</td></tr>"
        for p in store.payments() if p["booking_id"] not in known)
    return "Reconciliation", "Payments", (
        "<div class='card scroll'><table><tr><th>Booking</th><th class='num'>Total</th><th class='num'>Fee</th>"
        f"<th class='num'>Expected</th><th class='num'>Received</th><th>Status</th></tr>{body}{loose}</table></div>")


def ask_page(app, result=None, question=""):
    body = ("<p>Answers use only the uploaded files and house rules. This box cannot change or send anything.</p>"
            "<div class='card'><form method='post' action='/ask' class='row'>"
            f"<input name='question' style='flex:1;min-width:240px' maxlength='500' value='{escape(question)}' "
            "placeholder='e.g. What is the shortfall on BK-4410?' required><button>Ask</button></form>")
    if result:
        sources = f" &middot; Sources: {escape(', '.join(result['sources']))}" if result["sources"] else ""
        body += (f"<p class='answer'>{escape(result['answer'])}</p><div class='muted'>{escape(result['mode'])}"
                 f" &middot; Read as: {escape(result['understood'])}{sources}</div>")
    body += "</div><h2>Try asking</h2>" + empty("<br>".join(escape(q) for q in EXAMPLES))
    return "Questions about your data", "Ask the desk", body


def emails(app):
    store = app.store
    cards = "".join(
        f"<div class='card'><div class='eyebrow'>{mail.KINDS[kind]} &middot; Business time</div><h3>{title}</h3>"
        f"<p>{text}</p><div class='row'>" + button("/email", "Preview email", {"kind": kind, "back": "/emails"})
        + f"<a href='/eml?kind={kind}'>Download .eml</a></div><p style='margin-bottom:0'>"
        + button("/email", "Send to self", {"kind": kind, "send": "1", "back": "/emails"}, quiet=True) + "</p></div>"
        for kind, title, text in [
            ("morning", "Morning briefing", "Upcoming arrivals and the open action list."),
            ("afternoon", "Still open", "Only the problems that still need attention.")])
    attempts = store.rows("SELECT id, kind, business_date, status, created_at FROM outbox "
                          "WHERE status NOT LIKE 'preview%' ORDER BY id DESC LIMIT 20")
    history = empty("".join(map(outbox_line, attempts))) if attempts else "<p>No delivery attempts recorded.</p>"
    off = "" if mail.smtp_ready() else "<p class='muted'>Sending is off until email settings are added to .env.</p>"
    return "Manager inbox", "Email briefings", (
        "<p>Previews use the current business date and issue status. Delivery is restricted to your own address.</p>"
        f"<div class='two'>{cards}</div>{off}<h2>Delivery history</h2>{history}")


def outbox_line(h):
    return (f"<div><a href='/outbox?id={h['id']}'>{escape(h['kind'])} for {escape(h['business_date'])}</a>"
            f"<span class='muted'> &middot; {escape(h['status'])} &middot; {escape(h['created_at'])}</span></div>")


def history(app):
    store = app.store

    def table(heads, rows):
        if not rows:
            return empty("Nothing yet.")
        head = "".join(f"<th>{h}</th>" for h in heads)
        body = "".join("<tr>" + "".join(f"<td>{escape(str(v))}</td>" for v in row.values()) + "</tr>" for row in rows)
        return f"<div class='card scroll'><table><tr>{head}</tr>{body}</table></div>"

    made = store.rows("SELECT id, kind, business_date, status, created_at FROM outbox ORDER BY id DESC LIMIT 20")
    return "Audit trail", "Run history", (
        "<h2>Files imported</h2>"
        + table(["File", "Type", "Result", "When"],
                store.rows("SELECT filename, kind, summary, at FROM imports ORDER BY at DESC"))
        + "<h2>Emails generated</h2>" + (empty("".join(map(outbox_line, made))) if made else empty("Nothing yet."))
        + "<h2>Changes</h2>"
        + table(["When", "What", "Item", "Detail"],
                store.rows("SELECT at, event, key, detail FROM audit ORDER BY rowid DESC LIMIT 50")))


VIEWS = {"/": overview, "/reservations": reservations, "/payments": payments, "/ask": ask_page, "/emails": emails,
         "/history": history}


def render_page(app, path, flash="", **extra):
    app.store.refresh()  # the date may have moved on; done/open state is kept
    eyebrow, heading, body = VIEWS[path](app, **extra)
    return shell(app, path, eyebrow, heading, body, flash)


class Handler(BaseHTTPRequestHandler):
    app = None  # set by serve()

    def log_message(self, fmt, *args):
        pass  # request lines can contain issue keys; keep the console quiet

    def reply(self, body, status=200):
        data = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def redirect(self, message="", to="/"):
        to = to if to in PAGES or to.startswith("/outbox?id=") else "/"
        self.send_response(303)
        self.send_header("Location", to + ("?m=" + quote(message[:1500]) if message else ""))
        self.end_headers()

    def download(self, filename, data):
        self.send_response(200)
        self.send_header("Content-Type", "message/rfc822")
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def local(self):
        """Refuse other host names and cross-site form posts."""
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin")
        if host.rsplit(":", 1)[0] not in ("127.0.0.1", "localhost"):
            return False
        return self.command != "POST" or origin is None or origin == f"http://{host}"

    def do_GET(self):
        if not self.local():
            return self.reply(plain("Refused", "<p>Refused.</p>"), 403)
        url = urlparse(self.path)
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        store = self.app.store
        if url.path in PAGES:
            return self.reply(render_page(self.app, url.path, query.get("m", "")))
        if url.path == "/eml" and query.get("kind") in mail.KINDS:  # a file to open in a mail program
            return self.download(f"{query['kind']}.eml", mail.as_eml(store, query["kind"], self.app.base_url))
        if url.path == "/issue":  # a link in an email: shows the problem, changes nothing
            issue = store.issue(query.get("key", ""))
            if not issue:
                return self.reply(plain("Not found", "<p>Problem not found. <a href='/'>Dashboard</a></p>"), 404)
            if issue["status"] == "DONE":
                state, control = f"Already marked done {issue['done_at']}.", ""
            else:
                state = "Not done yet. Press the button to mark it done."
                if not issue["active"]:
                    state = "The latest data no longer shows this problem."
                control = button("/done", "\u2713 Confirm done", {"key": issue["key"]}) if issue["active"] else ""
            return self.reply(plain("Problem", f"<p>{escape(state)}</p>{issue_card(issue, control)}"
                                              "<p><a href='/'>Back to dashboard</a></p>"))
        if url.path == "/outbox" and query.get("id", "").isdigit():
            found = store.rows("SELECT subject, html FROM outbox WHERE id=?", (int(query["id"]),))
            if found:
                return self.reply(plain(found[0]["subject"], "<p><a href='/emails'>&larr; Email briefings</a></p>"
                                                           + found[0]["html"]))
        return self.reply(plain("Not found", "<p>Not found. <a href='/'>Dashboard</a></p>"), 404)

    def do_POST(self):
        if not self.local():
            return self.reply(plain("Refused", "<p>Refused.</p>"), 403)
        length = int(self.headers.get("Content-Length") or 0)
        if not 0 < length <= MAX_UPLOAD:
            return self.redirect("Upload is empty or larger than 2 MB. Nothing changed.")
        body = self.rfile.read(length)
        path = urlparse(self.path).path
        store = self.app.store
        try:
            if path == "/upload":
                message = BytesParser(policy=email_policy).parsebytes(
                    b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + body)
                files = [(p.get_filename(), p.get_payload(decode=True)) for p in message.iter_parts()
                         if p.get_filename()]
                if not files:
                    return self.redirect("Choose at least one file.")
                results = store.upload(files)
                return self.redirect("\n".join(
                    f"{r['file']}: {r['message']}" + "".join(f"\n  {e}" for e in r.get("errors", []))
                    for r in results))
            form = {k: v[0] for k, v in parse_qs(body.decode()).items()}
            if path == "/done":
                store.set_status(form.get("key", ""), "DONE")
                return self.redirect("Marked done. It will not come back if you upload the same data again.")
            if path == "/reopen":
                store.set_status(form.get("key", ""), "OPEN")
                return self.redirect("Reopened.")
            if path == "/date":
                store.set_today(form.get("date", ""))
                return self.redirect(f"Business date is now {R.day(store.today())}.", form.get("back", "/"))
            if path == "/ask":
                question = form.get("question", "")
                return self.reply(render_page(self.app, "/ask", result=ask.answer(store, question),
                                              question=question))
            if path == "/email":
                send = form.get("send") == "1"
                message = mail.produce(store, form.get("kind", ""), self.app.base_url, self.app.out_dir, send=send)
                if send:
                    return self.redirect(message, "/emails")
                latest = store.rows("SELECT MAX(id) AS id FROM outbox")[0]["id"]
                return self.redirect(to=f"/outbox?id={latest}")
        except (ImportError_, ValueError) as error:
            return self.redirect(str(error))
        return self.reply(plain("Not found", "<p>Not found.</p>"), 404)


class App:
    def __init__(self, store, base_url, out_dir):
        self.store, self.base_url, self.out_dir = store, base_url.rstrip("/"), out_dir


def scheduler(app, clock=datetime.now, sleep=time.sleep):
    """Sends at 08:00 and 14:00 computer time while the app is running. Once per business date each."""
    made = set()
    while True:
        moment = clock().strftime("%H:%M")
        for kind, start in mail.KINDS.items():
            late = f"{int(start[:2]) + 4:02d}:00"  # do not send a morning email in the evening after a restart
            slot = (kind, app.store.today())
            if start <= moment < late and slot not in made:
                try:
                    print(f"Scheduled {kind}: " + mail.produce(app.store, kind, app.base_url, app.out_dir,
                                                               send=mail.smtp_ready()))
                    made.add(slot)
                except Exception as error:
                    print(f"Scheduled {kind} failed: {type(error).__name__}")
        sleep(30)


def serve(app, port, schedule=False):
    Handler.app = app
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    if schedule:
        threading.Thread(target=scheduler, args=(app,), daemon=True).start()
    print(f"Dashboard: http://127.0.0.1:{port}  (scheduler {'on' if schedule else 'off'}). Ctrl+C to stop.")
    server.serve_forever()
