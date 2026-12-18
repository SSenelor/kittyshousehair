# Deployment guide

Pick one: **A** (your Windows PC or a Windows server) or **B** (a Linux server, recommended for a public website).
Whichever you choose, do the **go-live checklist** at the end.

## Settings (`.env`)

| Variable | Purpose |
|---|---|
| `DJANGO_DEBUG` | `1` while developing, **`0` in production** (the app refuses to start in production without a real secret key) |
| `DJANGO_SECRET_KEY` | Long random string. Generate: `python -c "import secrets;print(secrets.token_urlsafe(60))"` |
| `DJANGO_ALLOWED_HOSTS` | Your domain(s), comma separated |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | `https://yourdomain.com` |
| `SITE_URL` | `https://yourdomain.com` (used in email links) |
| `ADMIN_URL` | Unguessable path for the Django admin, e.g. `manage-k7x2q/` |
| `DB_ENGINE`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` | `DB_ENGINE=postgres` in production |
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS`, `DEFAULT_FROM_EMAIL` | SMTP for customer and admin emails |
| `BACKUP_DIR`, `BACKUP_KEEP` | Where backups go and how many to keep |
| `NOTIFICATION_CHANNELS` | `EMAIL` (WhatsApp/SMS adapters are not implemented) |

## A. Windows

### A1. Your own computer (development and trying it out)
See the README. `python manage.py runserver` is for testing only.

### A2. A Windows machine serving real customers
1. Install Python 3.12 and (recommended) PostgreSQL 16 for Windows. Create a database and user:
   ```sql
   CREATE USER kittys_house WITH PASSWORD 'a-long-password';
   CREATE DATABASE kittys_house OWNER kittys_house;
   ```
2. Copy the project to `C:\kittys_house`, then in PowerShell:
   ```powershell
   cd C:\kittys_house
   py -3.12 -m venv .venv; .venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   copy .env.example .env     # edit it: DEBUG=0, SECRET_KEY, DB_ENGINE=postgres, hosts, email, ADMIN_URL
   python manage.py migrate
   python manage.py init_site
   python manage.py collectstatic --noinput
   python manage.py createsuperuser
   python manage.py check --deploy
   ```
3. Run the server: `python scripts\serve_windows.py` (uses Waitress on 127.0.0.1:8000). Keep it running as a service with
   [NSSM](https://nssm.cc): `nssm install KittysHouse "C:\kittys_house\.venv\Scripts\python.exe" "C:\kittys_house\scripts\serve_windows.py"`.
4. Put a web server with HTTPS in front (IIS with URL Rewrite/ARR, or Caddy: `yourdomain.com { reverse_proxy 127.0.0.1:8000 }`).
   Serve `C:\kittys_house\staticfiles` and `media`; **never** `private_media` or `backups`.
5. Schedule the jobs: open PowerShell **as Administrator** and run `deploy\windows\register_tasks.ps1` (edit the folder inside the `.bat` files first).

## B. Linux server (Ubuntu 22.04 or 24.04)

```bash
sudo apt update && sudo apt install -y python3-venv python3-dev postgresql nginx certbot python3-certbot-nginx libjpeg-dev
sudo adduser --system --group --home /srv/kittys_house kitty

# PostgreSQL
sudo -u postgres psql -c "CREATE USER kittys_house WITH PASSWORD 'a-long-password';"
sudo -u postgres psql -c "CREATE DATABASE kittys_house OWNER kittys_house;"

# Code
sudo mkdir -p /srv/kittys_house && sudo chown kitty:www-data /srv/kittys_house
sudo -u kitty bash -c 'cd /srv/kittys_house && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt'
# copy the project files into /srv/kittys_house, create .env (chmod 600), then:
sudo -u kitty bash -c 'cd /srv/kittys_house && .venv/bin/python manage.py migrate && .venv/bin/python manage.py init_site && .venv/bin/python manage.py collectstatic --noinput && .venv/bin/python manage.py createsuperuser'
sudo chmod 600 /srv/kittys_house/.env && sudo chmod 700 /srv/kittys_house/private_media /srv/kittys_house/backups

# App server and web server (files are in deploy/)
sudo cp deploy/gunicorn.service /etc/systemd/system/kittys-house.service
sudo cp deploy/kittys-scheduled.* deploy/kittys-backup.* /etc/systemd/system/
sudo cp deploy/nginx.conf /etc/nginx/sites-available/kittys-house   # edit the domain first
sudo ln -s /etc/nginx/sites-available/kittys-house /etc/nginx/sites-enabled/
sudo systemctl daemon-reload
sudo systemctl enable --now kittys-house kittys-scheduled.timer kittys-backup.timer
sudo certbot --nginx -d yourdomain.com          # free HTTPS certificate, renews itself
sudo nginx -t && sudo systemctl reload nginx
sudo ufw allow OpenSSH && sudo ufw allow 'Nginx Full' && sudo ufw enable
```

Check: `systemctl list-timers | grep kittys` shows both timers; `journalctl -u kittys-house -f` shows the app log.

### Testing on PostgreSQL before launch (do this once)
The test suite was run on SQLite. Run it on PostgreSQL as a safety check, especially the concurrency tests:
```bash
# the database user needs permission to create a test database
sudo -u postgres psql -c "ALTER USER kittys_house CREATEDB;"
DB_ENGINE=postgres python manage.py test apps
```
The SQLite backup tests are skipped on PostgreSQL; backups there use `pg_dump` (install `postgresql-client`). Run
`python manage.py backup_db` once by hand and `--verify` the result.

## Backups and restore

`python manage.py backup_db` writes `kittys-backup-YYYYMMDD-HHMMSS.tar.gz` to `BACKUP_DIR` containing the database, `media/` and
`private_media/` (payment screenshots), checks it by reading it back, and removes older archives beyond `BACKUP_KEEP`.

**Copy backups off the machine** (another computer, cloud storage). A backup on the same disk is lost with the disk.
The archive holds customer data: encrypt it before it leaves the server (`gpg -c file.tar.gz`) and restrict access.

**Restore (SQLite):** stop the site, then
```
tar -xzf kittys-backup-....tar.gz -C restore_folder
copy restore_folder\database.sqlite3  ->  db.sqlite3      (replace the live file)
copy restore_folder\media and restore_folder\private_media back into the project
python manage.py migrate --check          (should report nothing to apply)
```
**Restore (PostgreSQL):** `pg_restore --clean --if-exists -h localhost -U kittys_house -d kittys_house restore_folder/database.dump`, then copy the two folders back and start the site.

A restore drill was run during development: after deleting the live database and restoring from a backup, the confirmed booking and its verified payment came back intact.
**Practise a restore on a spare machine once before you need it.**

## Updating the site later
```
# 1. take a backup   2. copy in the new code   3. then:
pip install -r requirements.txt
python manage.py migrate
python manage.py collectstatic --noinput
# restart the app (systemctl restart kittys-house, or restart the Windows service)
```

## Go-live checklist
- [ ] `DJANGO_DEBUG=0`, a real `DJANGO_SECRET_KEY`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `SITE_URL` set
- [ ] `python manage.py check --deploy` reports nothing except the HSTS-preload note (preload is a one-way commitment; enable `SECURE_HSTS_PRELOAD` only if you want it)
- [ ] HTTPS works and HTTP redirects to it
- [ ] `ADMIN_URL` changed; the owner has a long unique password; staff accounts are named individuals
- [ ] Email: place a test booking and confirm you receive the customer and admin emails (and check spam)
- [ ] Settings page filled in: contact details, MoMo and bank details, fees, deposit, policy hours
- [ ] **Do not run `seed_demo` on the live site.** Run `python manage.py init_site` instead: it creates the three sessions, the stylist and the Owner group, with no fake customers or bookings. Then add your own services under Dashboard, Services
- [ ] Both scheduled jobs are running (`run_scheduled` every 5 minutes, `backup_db` nightly) and a backup has been copied off the machine
- [ ] `private_media/` and `backups/` are **not** reachable through the web server
- [ ] A test booking made end to end on your phone: pay, verify, receive the confirmation
