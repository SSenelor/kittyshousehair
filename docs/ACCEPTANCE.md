# Acceptance report

Section 15 of the brief lists 20 scenarios. Each has an automated test in `apps/core/tests/test_acceptance.py` that drives the **real web
pages** (register, wizard, booking page, dashboard), not just internal functions. Result of the final run: **247 tests, all passing**
(SQLite, Python 3.12, Django 5.2).

| # | Scenario | Test | Result |
|---|---|---|---|
| 1 | Customer can register and log in | `test_01_customer_can_register_and_log_in` | Pass |
| 2 | Customer can browse services and prices | `test_02_customer_can_browse_services_and_prices` | Pass |
| 3 | Customer can select a date and one of the three sessions | `test_03_customer_can_pick_a_date_and_each_of_the_three_sessions` | Pass |
| 4 | Sunday bookings are rejected | `test_04_sunday_bookings_are_rejected` | Pass |
| 5 | Past dates cannot be booked | `test_05_past_dates_cannot_be_booked` | Pass |
| 6 | Blocked dates and sessions cannot be booked | `test_06_blocked_dates_and_sessions_cannot_be_booked` | Pass |
| 7 | Cannot book an already confirmed slot | `test_07_customer_cannot_book_an_already_confirmed_slot` | Pass |
| 8 | Two customers cannot reserve the same slot simultaneously | `test_08_simultaneous_reservations_for_one_slot_only_one_succeeds` (6 real threads: exactly 1 wins, 5 get a clean "taken") | Pass on SQLite |
| 9 | Night pricing correct | `test_09_night_service_pricing` (GH₵ 450 becomes 480) | Pass |
| 10 | Home pricing correct | `test_10_home_service_pricing` (450 becomes 500) | Pass |
| 11 | Night home includes both surcharges | `test_11_night_home_service_includes_both_surcharges` (530) | Pass |
| 12 | Part payment correct | `test_12_part_payment_is_calculated_correctly` (30% of 530 = 159, balance 371) | Pass |
| 13 | Customer can submit a payment reference | `test_13_customer_can_submit_a_payment_reference` (and it does not confirm the booking) | Pass |
| 14 | Administrator receives a notification | `test_14_administrator_receives_a_notification` | Pass |
| 15 | Administrator can verify or reject payment | `test_15_administrator_can_verify_or_reject_payment` | Pass |
| 16 | Customer receives confirmation after verification | `test_16_customer_receives_confirmation_after_verification` (email plus PDF) | Pass |
| 17 | Outstanding balance correct | `test_17_outstanding_balance_is_correct` (371 then 0, "paid in full" only when complete) | Pass |
| 18 | Administrator can block and reopen sessions | `test_18_administrator_can_block_and_reopen_sessions` | Pass |
| 19 | Customers can view their booking history | `test_19_customers_can_view_their_booking_history` | Pass |
| 20 | Works on mobile and desktop | `test_20_...` checks the responsive viewport and mobile styles. The visual check is `scripts/smoke_e2e.py` (below) | Pass |

## Browser smoke test (`scripts/smoke_e2e.py`, headless Chromium)

Run against a fresh install: 35 page loads at desktop (1280px) and phone (390px) widths across the public site and all 16 dashboard pages, plus
the full journey (browse, book, submit payment on a phone-sized screen, admin verifies, customer sees "Confirmed", confirm-dialog works).
**Result: 0 problems**: no JavaScript errors, no Content-Security-Policy violations, no sideways scrolling, every page returned OK.

## Other checks run

- The other ~227 tests cover everything beyond the checklist: payment rules, cancellation and change policy, loyalty maths, reviews, reports, exports, backups, error pages, security headers and query counts.
- Query counts do not grow with data (no N+1): home, services, bookings list, customers, calendar, payments, reports all use the same number of queries with 3 or 12 bookings.
- `python manage.py check --deploy` (production settings): only the HSTS-preload note, which is intentionally left to you.
- Backup restore drill: live database deleted, restored from a backup archive, confirmed booking and verified payment intact.
- Static analysis (pyflakes) clean in application code; no raw SQL, no `|safe`, no inline scripts or handlers (tests fail if any appear).

## NOT verified (please do these before relying on it)

1. **Live email.** Emails were tested with Django's test mail backend and the terminal backend. Send a real test booking through your SMTP provider.
2. **PostgreSQL.** The suite and the concurrency tests ran on SQLite. The PostgreSQL code path (row locking, `pg_dump` backups) is standard Django but has not been run here. See `docs/DEPLOYMENT.md` for how to run the suite on PostgreSQL.
3. **A real server deployment** (nginx, gunicorn or Waitress, HTTPS, systemd or Task Scheduler). The files in `deploy/` are written to the documented steps but were not executed on a live server.
4. **Real phones and browsers.** Mobile layout was tested at phone size in headless Chromium, not on physical iPhones or Android devices, Safari or Firefox.
5. **Real money flows.** Mobile Money and bank payments are manual by design; nothing was tested against a real MoMo account or statement.
6. **WhatsApp and SMS sending, Paystack/Hubtel, Google Maps address search**: not built (see the README table).
7. **Load.** Not load-tested. The design suits a single salon; a traffic spike (a big promotion) would need a load test.
8. **Independent security review.** Automated tests and code review only.
9. **Accessibility audit** beyond sensible basics (labels, contrast, keyboard use, skip link).
10. **Fonts need internet.** Pages use Google Fonts; offline they fall back to system fonts.
