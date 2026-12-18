# Architecture

## Apps (`apps/`)

| App | Responsibility |
|---|---|
| `core` | `BusinessSettings` (single row of owner-editable rules), `AuditLog` (append-only), upload validation and image re-encoding, middleware, backup command |
| `accounts` | Email-login `User`, `CustomerProfile` (phone, referral code, loyalty balance), rate-limited login, registration, password reset, customer dashboard |
| `catalog` | `ServiceCategory`, `Service`, `GalleryImage`, public catalogue and gallery pages |
| `scheduling` | `Branch`, `Resource` (the bookable chair/stylist), `BookingSession` (3 sessions), `ScheduleBlock`, the **availability engine**, block/reopen services |
| `bookings` | `Booking`, pricing, the six-step wizard, the **reservation engine**, cancellations and change requests, reminder jobs |
| `payments` | `Payment`, `PaymentVerification`, the verification workflow, private evidence storage, PDF receipts |
| `notifications` | `Notification` rows and the delivery channel layer (email live; WhatsApp/SMS adapters) |
| `marketing` | `Promotion`, `LoyaltyTransaction`, `Review`, loyalty rules |
| `dashboard` | Staff and owner pages, statistics, reports, exports |

Multiple stylists or branches later: add `Resource` rows. Every availability query already filters by resource.

## Booking states

```
RESERVED --(customer submits payment reference)--> PENDING_VERIFICATION --(you verify the deposit)--> CONFIRMED --> COMPLETED
    |  hold lapses                                        |  you reject (reason required): back to RESERVED, fresh hold
    v                                                     v
 EXPIRED                          any live state --(cancel)--> CANCELLED
```
Slot-holding states: RESERVED (while its hold is live), PENDING_VERIFICATION, CONFIRMED, COMPLETED.
EXPIRED and CANCELLED release the slot. "Available" is not a stored state: it is the absence of a holder.

## Preventing double bookings (three layers)

1. **Resource row lock** (`SELECT ... FOR UPDATE`) inside a transaction serialises concurrent attempts (PostgreSQL). SQLite uses `BEGIN IMMEDIATE`.
2. **Re-check inside the lock** of Sunday/closed days, past times, blocks, and existing holders, after releasing lapsed holds.
3. **Database partial unique constraint** on (resource, date, session) for slot-holding statuses. Even a bug cannot create two holders.

The wizard UI is a convenience only. `create_reservation()` is the only code path that creates bookings.

## Money rules (`bookings/pricing.py`)

`total = base + night surcharge (night session) + home fee (home service) - promo - loyalty points`. All `Decimal`, rounded half-up.
Deposit is a percentage (or fixed amount) of the total, capped at the total. `balance = total - verified payments`.
Verified payments count at the amount the administrator confirmed.

## Payment workflow (`payments/services.py`)

submit (PENDING) -> admin verify / reject (reason) / request info -> booking confirms only when verified money reaches the deposit.
Every decision writes a `PaymentVerification` row and an audit entry. Verification locks the payment and booking rows, so two admins
cannot both count one payment.

## Scheduled work (`run_scheduled`)

Releases lapsed holds, warns 10 minutes before a hold ends, sends the 24-hour and 3-hour reminders. Lapsed holds are also released on
demand whenever someone books that slot, so correctness never depends on the job running; only reminders and warnings do.
