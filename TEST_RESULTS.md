# Test results (30 December 2026, Windows 11, Python 3.15)

## Expected figures, worked out from the source files

| Booking | Calculation | Expected | Received | Result |
|---|---|---|---|---|
| AB-6P9 | 500 x 0.97 | 485.00 | 485.00 | reconciled |
| BK-4410 | 600 x 0.85 | 510.00 | 470.00 | 40.00 short |
| AB-7Q2 | 1190 x 0.97 | 1154.30 | 1154.30 | reconciled |

Received 485.00 + 150.00 + 470.00 + 1154.30 = 2259.30, of which 150.00 has no booking ID.

Day 1 problems (8): over capacity (VR-204), double booking Villa A 18-21 Jan, possible duplicate
(AB-7Q2 / MAN-07), 01:00 arrival (VR-204), no cleaner Sunday 17 Jan (Villa B), refund instruction in a guest
note (BK-5590), 40.00 shortfall (BK-4410), unmatched 150.00.

## Automated tests: 24 run, 24 passed

Covered: the figures and problems above; identical, renamed and re-encoded re-uploads; Done surviving a
restart; synthetic Day 2; broken and invalid files; 2 pm email excluding ticked items; one send per date to
self only (fake mail server); email link not marking done; cross-site post refused; HTML escaping; Ask box
unknowns, action refusal, unavailable model and invalid model reply.

## Checked in the browser

Uploaded the two Day 1 files through the form, previewed the morning email, ticked one problem, previewed
the 2 pm email, asked the BK-4410 shortfall question (run before the key was added, so it used the labelled keyword match).

## Real model check

`claude-haiku-5-5`, 15 questions on the Day 1 files, 15 answered as expected: exact figures, house rules,
"I don't know" cases (Vrbo fee, phone number, unknown guest, forecast, pool), guest count and a refused
refund request. This is one run on these questions, not a guarantee for every wording.

## Not verified

- **Real email: not sent** (no SMTP settings).
- Scheduler at real 08:00 / 14:00: not observed.
- Hosted deployment: none.
