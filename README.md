# Kitty's House Beauty Services: Salon Booking Platform

*Your hair fantasy is my art.* A Django web application for online hair appointment booking with part payments
(manual Mobile Money / bank reference verification), schedule clash prevention and an owner dashboard.

**Status: complete (all 7 phases).** 247 automated tests pass. See `docs/ACCEPTANCE.md` for the checklist results and,
just as important, what has **not** been verified yet.

| Read this | For |
|---|---|
| `docs/DEPLOYMENT.md` | Running it on Windows, and putting it live (PostgreSQL, HTTPS, scheduled jobs, backups, restore) |
| `docs/ARCHITECTURE.md` | How it is built: apps, models, booking states, how double bookings are prevented |
| `docs/SECURITY.md` | The protections in place, and your own security checklist |
| `docs/ACCEPTANCE.md` | The 20-point test checklist mapped to automated tests, and known gaps |

## Run it on your Windows computer (PowerShell)

```powershell
cd kittys_house
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env          # then open .env and set DJANGO_SECRET_KEY
python manage.py migrate
python manage.py seed_demo      # sample services, sessions and bookings
python manage.py createsuperuser
python manage.py runserver
```

Open http://127.0.0.1:8000/. Sign in at `/account/login/`. Staff and superusers then see a **Dashboard** button in the site's top menu on every page (and on their account page); it opens `/dashboard/`.
If PowerShell blocks the activate script, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once.

**First things to do in the dashboard (Settings):** your real phone, WhatsApp, email and address; Mobile Money and bank
details (customers see these when paying); social links; the night and home-service fees; the deposit percentage.
The demo data uses placeholder numbers and `@example.com` customers. Add real photos under Services and Gallery.

## What it does

**Customers:** browse services and prices; book in six steps (service, salon or home, date, session, details, review);
see a full price breakdown; hold a slot while paying a deposit; submit the payment reference and screenshot; track status;
download receipts and confirmations (PDF); cancel or request changes under your policy hours; earn and spend loyalty
points; refer friends; leave reviews.

**You (owner):** dashboard with revenue and booking charts; verify, reject or query payments; record cash payments;
manage bookings (reschedule, cancel, notes); calendar with day, week and month views; block sessions, days or date
ranges (never over a live booking); approve customer requests; moderate reviews; manage services, gallery (with a click-to-position photo cropper), promo
codes, customers and all business settings; analytics; CSV and Excel exports; audit log.

## Commands you will use

| Command | What it does |
|---|---|
| `python manage.py init_site` | **Live site setup**: sessions, stylist, Owner group. No demo data |
| `python manage.py seed_demo` | Sample services and bookings for *trying things out only* |
| `python manage.py run_scheduled` | **Schedule every 5 minutes.** Releases lapsed holds, sends hold-expiry warnings and appointment reminders |
| `python manage.py backup_db` | Verified backup of database, photos and payment evidence (schedule nightly) |
| `python manage.py backup_db --verify FILE` | Check an existing backup is intact |
| `python manage.py test apps` | Run all 247 tests |
| `python scripts/smoke_e2e.py` | Browser smoke test of the real journey (needs Playwright) |

## Roles

- **Staff** (`is_staff`): bookings, calendar, payments, requests, reviews, customers, alerts.
- **Owner** (superuser, or staff in the *Owner* group): additionally settings, services and prices, gallery, promotions,
  reports, exports and the audit log. The Django admin (`/django-admin/`, change it with `ADMIN_URL`) is superusers only.
- Create staff in the Django admin, tick *Staff status*, and add them to the *Owner* group only if they should manage prices and settings.

## Key rules the code enforces

- A booking is only confirmed after **you** verify the deposit. A customer-typed reference proves nothing.
- Balances count only verified money, and use the amount *you* confirm, not what the customer typed.
- One booking per slot, enforced by a database constraint, a row lock and a re-check inside the lock.
- Sunday is always closed. Past dates, blocked sessions and full days cannot be booked, checked on the server every time.
- Prices are copied onto each booking, so later price changes never alter existing bookings.
- Customers cancel directly only outside the cancellation window (default 48 hours) and with no payment pending;
  otherwise it is a request you decide. Date or session changes are always requests.
- Payment screenshots are stored privately and re-encoded; they are served only to the booking's owner and staff.

## Integrations: honest status

| Item | Status |
|---|---|
| Mobile Money / bank payments | **Manual verification** (your choice). No gateway is connected. Paystack or Hubtel can be added later; the payment records already store everything a gateway needs. |
| Email (SMTP) | Built and tested with Django's test mail backend. **Not tested against a live mail server**: set `EMAIL_*` in `.env` and send yourself a test booking. |
| WhatsApp | Customer-support **links** and a chat button only. WhatsApp *message sending* is an adapter that needs a Meta Business account; see `apps/notifications/channels.py`. Not implemented. |
| SMS | Same adapter, not implemented. |
| Google Maps | Customers can share a GPS pin or paste a Maps link for home service. Address search (Places) is **not** built. |
| PostgreSQL | Supported and documented. **Tested on SQLite only**; run the test suite against PostgreSQL before going live (instructions in `docs/DEPLOYMENT.md`). |
