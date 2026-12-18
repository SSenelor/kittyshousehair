"""Browser smoke test (needs: pip install playwright && playwright install chromium).

    SMOKE_BASE=http://localhost:8000 SMOKE_ADMIN_EMAIL=you@x.com SMOKE_ADMIN_PASSWORD=... python scripts/smoke_e2e.py

Walks the real journey: browse, book, pay, admin verifies, customer sees confirmation. Fails on any JavaScript error,
Content-Security-Policy violation, non-OK page, or horizontal scrolling on a phone-sized screen.
"""
import os
import sys

from playwright.sync_api import sync_playwright

BASE = os.getenv("SMOKE_BASE", "http://localhost:8000").rstrip("/")
EMAIL, PASSWORD = os.getenv("SMOKE_ADMIN_EMAIL", ""), os.getenv("SMOKE_ADMIN_PASSWORD", "")
problems, checked = [], 0


def check_page(page, path, label=None):
    global checked
    r = page.goto(BASE + path, wait_until="load")
    checked += 1
    if r is None or r.status >= 400:
        problems.append(f"{path}: HTTP {r.status if r else 'none'}")
    if page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1"):
        problems.append(f"{path}: horizontal scroll at {page.viewport_size['width']}px")


def new_page(browser, w, h, tag):
    ctx = browser.new_context(viewport={"width": w, "height": h})
    page = ctx.new_page()
    page.on("pageerror", lambda e: problems.append(f"[{tag}] JS error: {e}"))
    page.on("console", lambda m: problems.append(f"[{tag}] CSP: {m.text[:140]}") if m.type == "error" and ("Content Security Policy" in m.text or "Refused to" in m.text) else None)
    return page


with sync_playwright() as p:
    browser = p.chromium.launch()
    for tag, w, h in (("desktop", 1280, 900), ("phone", 390, 844)):
        pg = new_page(browser, w, h, tag)
        for path in ("/", "/services/", "/gallery/", "/account/login/", "/account/register/", "/book/", "/book/find/", "/robots.txt"):
            check_page(pg, path)
        pg.goto(BASE + "/services/")
        first = pg.locator("a:has-text('Book this style')").first.get_attribute("href")
        check_page(pg, first)
    # full customer journey on a phone-sized screen
    pg = new_page(browser, 390, 844, "journey")
    pg.goto(BASE + "/services/"); pg.locator("a:has-text('Book this style')").first.click()
    pg.check("input[value=SALON]", force=True); pg.click("text=Continue")
    pg.wait_for_selector("button.cal-cell.open"); pg.locator("button.cal-cell.open").nth(2).click()
    pg.click("button.sess:not([disabled]) >> nth=0")
    pg.fill("#id_name", "Smoke Test"); pg.fill("#id_email", "smoke@example.com"); pg.fill("#id_phone", "024 555 0100")
    pg.click("text=Review booking"); check_page(pg, "/book/review/"); pg.click("[data-once]"); pg.wait_for_url("**/book/KH-*/")
    ref = pg.url.rstrip("/").split("/")[-1]
    pg.fill("#id_reference", "SMOKE" + ref[-4:] + "01"); pg.click("text=Submit payment details"); pg.wait_for_selector("text=We are verifying")
    print("customer journey ok, booking", ref)
    if EMAIL and PASSWORD:
        adm = new_page(browser, 1280, 900, "admin")
        adm.goto(BASE + "/account/login/"); adm.fill("#id_username", EMAIL); adm.fill("#id_password", PASSWORD); adm.click("button[type=submit]")
        adm.goto(BASE + "/"); assert adm.locator("a.nav-dash").count() == 1, "staff Dashboard link missing from the public header"
        for path in ("/dashboard/", "/dashboard/bookings/", "/dashboard/calendar/", "/dashboard/calendar/?view=week", "/dashboard/calendar/?view=day",
                     "/dashboard/payments/", "/dashboard/requests/", "/dashboard/reviews/", "/dashboard/customers/", "/dashboard/services/",
                     "/dashboard/gallery/", "/dashboard/services/new/", "/dashboard/promotions/", "/dashboard/reports/", "/dashboard/export/", "/dashboard/settings/", "/dashboard/notifications/", "/dashboard/audit/"):
            check_page(adm, path)
        adm.goto(BASE + "/dashboard/payments/?q=" + ref); adm.locator("table a.btn", has_text="Review").first.click(); adm.click("button:has-text('Verify payment')")
        adm.wait_for_selector(".msg"); pg.reload()
        assert "Confirmed" in pg.inner_text(".badge"), "booking did not become confirmed after verification"
        print("admin verification ok; customer sees:", pg.inner_text(".badge"))
        # confirm-dialog buttons work without inline handlers
        adm.goto(BASE + f"/dashboard/bookings/{ref}/")
        dialogs = []; adm.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        adm.fill("#id_reason", "smoke test"); adm.click("button:has-text('Cancel booking')"); adm.wait_for_timeout(300)
        assert dialogs, "confirm dialog did not appear (data-confirm handler broken)"; print("confirm dialog ok:", dialogs[0])
    browser.close()

print(f"pages checked: {checked}; problems: {len(problems)}")
for x in problems:
    print(" -", x)
sys.exit(1 if problems else 0)
