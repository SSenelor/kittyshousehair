# Security

## Protections in place

| Area | What is done |
|---|---|
| Passwords | PBKDF2-SHA256 with salt, minimum 8 characters, common/numeric/similar passwords rejected |
| Login | Email login; 5 failed attempts per email in 15 minutes locks that email out; per-IP limit; registration, password reset, booking lookup and payment submissions are rate limited |
| Sessions | HttpOnly, SameSite=Lax, Secure in production; **staff sessions expire after 2 hours idle** (`STAFF_SESSION_IDLE_SECONDS`) |
| CSRF | Django CSRF on every form; friendly page on failure |
| XSS | Templates auto-escape; no `|safe`; **Content-Security-Policy** forbids inline and third-party scripts (no inline handlers anywhere); user text is escaped everywhere, tested |
| SQL injection | Django ORM only: no raw SQL, `.extra()` or cursors in application code (a test fails if any appear) |
| Access control | `/dashboard/` staff only; settings, services, prices, reports, exports, audit log owner only; Django admin superuser only at a configurable URL; customers can only open their own bookings; guests need the reference **and** the email or phone |
| Clickjacking / sniffing | `X-Frame-Options: DENY`, `frame-ancestors 'none'`, `nosniff`, referrer policy, permissions policy |
| Caching | Dashboard, account, booking and payment pages are `no-store`; dashboard is `noindex`; `robots.txt` hides private areas |
| Uploads | Size cap (5 MB), extension and real-content check, **re-encoded as JPEG** (strips metadata and any hidden payload), random file names |
| Payment evidence | Stored in `private_media/` outside the public media folder; served only through an access-checked view |
| Payment integrity | A customer reference never confirms a booking; staff verify; each verification locks rows so a payment cannot be counted twice; references cannot be reused |
| Double submits | The wizard is single-use; the database allows one holder per slot |
| Accountability | Append-only audit log: verifications, rejections, recorded payments, cancellations, reschedules, settings changes (with before and after), exports, staff sign-ins and failed sign-ins (never passwords) |
| Secrets | `.env` is not part of the project files; production refuses to start with the development key |
| Card data | Never collected or stored |
| Errors | Custom 403/404/500 pages that reveal nothing; failures in email delivery never break a booking |

## What this does not cover (your responsibility)

- **Server hardening and patching** (operating system updates, firewall, SSH keys).
- **HTTPS**: required. Without it, passwords and payment references travel in clear text.
- **Backups off the machine**, and encrypting them.
- **Two-factor authentication** for the owner login is not built in. Use a long unique password and a password manager. (Adding `django-otp` is a sensible next step.)
- **Staff offboarding**: untick *Active* on the user in the Django admin the day someone leaves.
- **Phishing and mobile-money fraud** (fake payment screenshots): always check the amount in *your own* MoMo or bank records before verifying. The system makes you enter the amount you actually received for this reason.
- **Data protection law** (Ghana's Data Protection Act, 2012): you collect names, phones, emails and addresses. Register with the Data Protection Commission if required, publish a privacy notice, and delete data you no longer need.
- This build has had **automated** security testing and a code review, **not** an independent penetration test.

## Reporting a problem
Treat any suspected breach as urgent: change the owner password and `DJANGO_SECRET_KEY` (this signs everyone out), review the audit log
(Dashboard, Audit log) and `logs/app.log`, and restore from a backup if data was altered.
