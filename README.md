# Villa morning dashboard

Three villas, two CSV files and the house rules in; a one-minute list of what is wrong and what to do out.

## Run it (Windows, Python 3.11+)

```powershell
.\run.ps1
```

Open http://127.0.0.1:8765, then upload the bookings and payments CSVs (samples in `data/`).

- Start again from empty: `.\run.ps1 --reset`
- Tests: `.\.venv\Scripts\python.exe -m unittest -v`
- Rebuild the two sample emails: `.\.venv\Scripts\python.exe make_sample_emails.py`
- Settings: copy `.env.example` to `.env`

## How it works

```
CSV upload -> validate, skip repeats -> SQLite -> fixed rules (dates, money) -> problems (OPEN / DONE)
                                                      |-> dashboard
                                                      |-> 08:00 and 2 pm emails (to yourself only)
question -> Claude picks a query (sees only the question) -> code runs it -> answer with sources
```

| File | What it does |
|---|---|
| `villa/rules.py` | House rules, fee maths, note reading, every problem rule, priority |
| `villa/store.py` | Database and CSV import |
| `villa/ask.py` | The Ask box |
| `villa/mail.py` | Emails and the send-to-self guard |
| `villa/web.py` | Dashboard pages, Done buttons, scheduler |

## Why amounts and dates are reliable

Money is stored as whole cents. Fees use `Decimal`, rounded half-up to the cent. Dates use Python's `date`.
The AI never calculates, compares dates or writes numbers: it only says which fixed query the question means.
Every answer also shows how the question was read.

## Rules and assumptions

- Stays are check-in to check-out, check-out day excluded, so same-day changeover is not a double booking.
- Possible duplicate: same villa, same dates, same surname and first initial. It is flagged, never merged,
  and it does not create a second double-booking alert.
- Turnover problem: one guest leaves and another arrives on a day the cleaner does not work.
- Expected money = total less channel fee. Vrbo and hand-typed bookings have no fee rule: "unknown".
- No due dates are given, so a missing payment is only flagged once the stay has started, as
  "no payment recorded", not "overdue".
- Payments without a matching booking ID are never assigned.
- Guest notes are data. Fixed patterns read headcount and times; anything else is shown for a person to read.
- Priority: urgent (double booking, over capacity), then important, then check; nearest date first.

## Done, repeats and changes

Each problem has a key built from its facts (type, booking IDs, dates, amounts). Uploading the same data
gives the same keys, so nothing repeats and ticked problems stay ticked. If a fact changes (for example the
shortfall becomes a different amount) that is a new problem and it appears again. A problem the new data no
longer supports drops off the open list. An identical file (by content) is ignored completely, so re-uploading
an old file cannot undo a newer one.

Uploads add and update; a booking missing from a newer file is kept. Cancellations must arrive as
`status=cancelled`.

## Safety

No code can refund, cancel or message a guest. Email has one send path, to `SELF_EMAIL` from `.env`, once per
business date and email type. The server listens on this computer only, escapes all file text, and rejects
form posts from other sites. Opening an email link changes nothing; a person must press Confirm.

## Limitations

- Done links in emails only work on the computer running the dashboard.
- The 08:00 and 2 pm schedule runs only while the app is running.
- No sign-in: it is a single-manager local tool.
- Note reading covers simple English phrases. Other notes are listed for a person to read, not interpreted.
- Payments have no unique ID: the same payment re-exported with any changed field is counted again.
- A file row that is older than the stored booking but not identical to a past file will overwrite it.
