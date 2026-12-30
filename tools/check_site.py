"""Automated check of the whole website. Run before every pull request.

    .venv/Scripts/python tools/check_site.py          # local checks (a few seconds + the build)
    .venv/Scripts/python tools/check_site.py --live   # also check https://arcooling.in

Local checks use a throwaway database and a test admin login, so your real data, .env and
admin password are never touched:
  - every public page renders (200, with a <title>); unknown pages give 404
  - every public page and the 404 page load the Google tag exactly once; the admin pages
    (login, dashboard, edit) contain no Google Analytics / Tag Manager code at all
  - the privacy page mentions Google Analytics and does not say "has no analytics"
  - every social share page (/go/<id>/) renders and its picture exists
  - social posts API: posts sent with the token are live at /go/<id>/ at once with their
    pictures (image/jpeg, nosniff); wrong or missing tokens, bad fields, bad targets and bad
    pictures are refused and save nothing; repeats get 409; the admin Social posts pages list,
    show and delete (CSRF and a confirmation needed); a re-import of the content keeps them;
    the log names ids only (wrong tokens: address and time, never what was sent); the
    nightly backup copy works and keeps the newest copies; a backup option with no value
    gives the usage text
  - social posts sending tool (tools/social_api.py): refuses plain http:// except
    127.0.0.1 / localhost / [::1], and never follows a redirect (the token is not sent on)
  - admin: locked when logged out, login with the security token works, a wrong password
    and a form without the token are refused, the dashboard and an edit page open
  - sitemap.xml lists exactly the public pages (no admin, share or thank-you pages), each
    one opens; robots.txt has the expected text; /favicon.ico is the site icon
  - enquiries: both forms are saved with a reference before any email, routed to the right
    team, protected against double taps and repeats, checked on the server (bad input,
    spam trap, other sites, flooding); a failed email keeps the enquiry for retry from the
    admin; nothing personal reaches the log; the no-JavaScript post reaches the thank-you page
  - HVAC calculators: every calculator page opens and its example calculates in each mode
    through /api/hvac/calculate/<slug>; results match independent reference values (ASHRAE
    psychrometric chart, ASHRAE duct friction chart, Crane pipe data, unit definitions); bad
    input is refused field by field; the same inputs give the same calculation ID; hvac.js
    holds no conversion factors; the About us menu lists the calculators
  - the static build (tools/build_static.py) succeeds, its internal link and sitemap checks
    pass, and its sitemap.xml and robots.txt match what the app serves
With --live, the same files and every page in the live sitemap are fetched from the live
site (or from --live-url); a missing file is a failure. The live home page must load the
Google tag once, and the live /admin/login page must load none.
Exits with status 1 if anything fails.
"""

import argparse
import os
import re
import secrets
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIVE_URL = "https://arcooling.in"
SITEMAP_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
# Written out here rather than imported from app.py, so the check is an independent
# statement of what robots.txt must say (a mistake there can hide the whole site).
ROBOTS_TEMPLATE = "User-agent: *\nAllow: /\nDisallow: /admin\n\nSitemap: {site}/sitemap.xml\n"
FORBIDDEN_IN_SITEMAP = ("/admin", "/go/", "/enquiry/thank-you/", "/media/", "/api/")
# The Google Analytics loader in base.html. Public pages must have it exactly once (twice
# would double-count visits).
GOOGLE_TAG = "googletagmanager.com/gtm.js?id=GTM-WZFNQQXC"
# Anything that would make an admin page talk to Google Analytics / Tag Manager. Admin
# visits are not customers, and the privacy page says they are not sent to Google.
TRACKING_MARKERS = ("googletagmanager.com", "google-analytics.com", "gtag(", "dataLayer")

failures = []


def check(ok, label, detail=""):
    print(f"  {'PASS' if ok else 'FAIL'}  {label}{f'  ({detail})' if detail and not ok else ''}")
    if not ok:
        failures.append(label)


def load_app():
    """Import the app with a throwaway database and test login (set before import)."""
    temp = Path(tempfile.mkdtemp(prefix="ar-check-"))
    os.environ.update({
        "AR_DATABASE_PATH": str(temp / "check.db"),
        "SECRET_KEY": secrets.token_hex(32),
        "AR_ADMIN_USERNAME": "check-admin",
        "AR_ADMIN_PASSWORD": secrets.token_urlsafe(16),
        "AR_DEBUG": "0",
        # Enquiries go to a throwaway file and are never emailed during checks.
        "AR_ENQUIRIES_DB_PATH": str(temp / "enquiries.db"),
        "AR_NOTIFY_BACKEND": "log",
        # Social posts sent through the API go to a throwaway folder, with a test token.
        "AR_SOCIAL_DIR": str(temp / "social"),
        "AR_SOCIAL_API_TOKEN": secrets.token_urlsafe(32),
    })
    os.environ.pop("AR_BEHIND_PROXY", None)   # HTTPS-only cookies would block the test login
    os.environ.pop("AR_STATIC_BUILD", None)
    sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
    import app as site  # noqa: E402
    import build_static  # noqa: E402

    return site, build_static


def tag_count(html):
    return html.count(GOOGLE_TAG)


def tracking_found(html):
    """The Google Analytics / Tag Manager markers present in a page (empty list = none)."""
    return [marker for marker in TRACKING_MARKERS if marker in html]


def csrf_token(html):
    match = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', html)
    return match.group(1) if match else ""


def check_pages(site, build_static):
    print("Public pages")
    client = site.app.test_client()
    paths = build_static.page_paths(site)
    bad, bad_tag = [], []
    for path in paths:
        response = client.get(path)
        if response.status_code != 200 or b"<title>" not in response.data:
            bad.append(f"{path} -> {response.status_code}")
        if (count := tag_count(response.get_data(as_text=True))) != 1:
            bad_tag.append(f"{path}: {count}")
    check(not bad, f"{len(paths)} pages render", "; ".join(bad[:5]))
    not_found = client.get("/this-page-does-not-exist/")
    check(not_found.status_code == 404, "unknown page gives 404")
    if (count := tag_count(not_found.get_data(as_text=True))) != 1:
        bad_tag.append(f"404 page: {count}")
    check(not bad_tag, "public pages load the Google tag exactly once", "; ".join(bad_tag[:5]))
    # While the tag is on public pages, the privacy page must say so (it once said the
    # opposite). Catches the two drifting apart in our own code.
    privacy = client.get("/privacy/").get_data(as_text=True)
    check("Google Analytics" in privacy and "has no analytics" not in privacy,
          "privacy page explains Google Analytics (no \"has no analytics\")")

    print("Social share pages")
    posts = site.get_social_posts()
    bad = [p["id"] for p in posts
           if client.get(f"/go/{p['id']}/").status_code != 200 or not site.social_post_image_exists(p)]
    check(not bad, f"{len(posts)} share pages and pictures", ", ".join(bad))
    check(client.get("/go/no-such-post/").status_code == 404, "unknown share page gives 404")


def sitemap_entries(xml_bytes):
    """(loc, lastmod) pairs from a sitemap, or None if it is not a valid sitemap."""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return None
    if root.tag != f"{SITEMAP_NS}urlset":
        return None
    return [(url.findtext(f"{SITEMAP_NS}loc", ""), url.findtext(f"{SITEMAP_NS}lastmod", ""))
            for url in root.iter(f"{SITEMAP_NS}url")]


def bad_locs(locs, site_url):
    """Sitemap addresses that are not full page addresses, or that must never be listed."""
    return [loc for loc in locs
            if not loc.startswith(site_url + "/") or not loc.endswith("/")
            or any(part in loc for part in FORBIDDEN_IN_SITEMAP)]


def favicon_bytes():
    return (ROOT / "static" / "favicon.ico").read_bytes()


def check_seo_files(site, build_static):
    """sitemap.xml, robots.txt and favicon.ico as the app serves them (also on the live server)."""
    print("Sitemap, robots.txt, favicon")
    client = site.app.test_client()

    response = client.get("/sitemap.xml")
    check(response.status_code == 200 and "xml" in response.content_type, "sitemap.xml is served as XML",
          f"{response.status_code} {response.content_type}")
    entries = sitemap_entries(response.data)
    check(entries is not None, "sitemap.xml is a valid sitemap (urlset)")
    entries = entries or []
    locs = [loc for loc, _ in entries]
    paths = [loc.removeprefix(site.SITE_URL) for loc in locs]
    expected = set(build_static.page_paths(site)) - site.NOT_IN_SITEMAP
    check(len(paths) == len(set(paths)), "no page listed twice")
    missing, extra = sorted(expected - set(paths)), sorted(set(paths) - expected)
    check(not missing and not extra, f"sitemap lists the {len(expected)} public pages",
          f"missing {missing[:3]}, extra {extra[:3]}")
    bad = bad_locs(locs, site.SITE_URL)
    check(not bad, "addresses are full, end with /, no admin, share or thank-you pages", "; ".join(bad[:5]))
    not_ok = [f"{p} -> {code}" for p in paths if (code := client.get(p).status_code) != 200]
    check(not not_ok, "every page in the sitemap opens", "; ".join(not_ok[:5]))
    today = date.today().isoformat()
    bad_dates = sorted({lastmod for _, lastmod in entries
                        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", lastmod) or lastmod != today})
    check(entries and not bad_dates, "every lastmod is today's date (YYYY-MM-DD)", ", ".join(bad_dates[:3]))

    response = client.get("/robots.txt")
    expected_robots = ROBOTS_TEMPLATE.format(site=site.SITE_URL)
    check(response.status_code == 200 and response.content_type.startswith("text/plain")
          and response.get_data(as_text=True) == expected_robots,
          "robots.txt has the expected text", f"{response.status_code} {response.content_type}")

    response = client.get("/favicon.ico")
    check(response.status_code == 200 and response.content_type.startswith("image/")
          and response.data == favicon_bytes(),
          "/favicon.ico is the site icon", f"{response.status_code} {response.content_type}")


def check_admin(site):
    print("Admin")
    client = site.app.test_client()
    username, password = os.environ["AR_ADMIN_USERNAME"], os.environ["AR_ADMIN_PASSWORD"]
    response = client.get("/admin")
    check(response.status_code == 302 and "/admin/login" in response.location, "dashboard locked when logged out")

    login_page = client.get("/admin/login").get_data(as_text=True)
    token = csrf_token(login_page)
    check(bool(token), "login form has a security token")
    tracking = {"/admin/login": tracking_found(login_page)}
    response = client.post("/admin/login", data={"csrf_token": token, "username": username, "password": "wrong-password-1"})
    check(response.status_code == 401, "wrong password refused", str(response.status_code))
    response = client.post("/admin/login", data={"username": username, "password": password})
    check(response.status_code == 400, "login without token refused", str(response.status_code))
    response = client.post("/admin/login", data={"csrf_token": token, "username": username, "password": password})
    check(response.status_code == 302 and response.location.endswith("/admin"), "correct login works", str(response.status_code))

    dashboard = client.get("/admin")
    check(dashboard.status_code == 200 and b'class="edit"' in dashboard.data, "dashboard opens with edit links")
    tracking["/admin"] = tracking_found(dashboard.get_data(as_text=True))
    edit_link = re.search(r'href="(/admin/[^"]+/edit)"', dashboard.get_data(as_text=True))
    check(bool(edit_link), "dashboard links to an edit page")
    if edit_link:
        edit_page = client.get(edit_link.group(1))
        check(edit_page.status_code == 200, f"edit page opens ({edit_link.group(1)})")
        tracking[edit_link.group(1)] = tracking_found(edit_page.get_data(as_text=True))
        response = client.post(edit_link.group(1), data={"json_data": "{}"})
        check(response.status_code == 400, "save without token refused", str(response.status_code))
    found = [f"{page}: {', '.join(markers)}" for page, markers in tracking.items() if markers]
    check(not found, f"admin pages load no Google tag ({len(tracking)} checked)", "; ".join(found))


def check_enquiries(site):
    """Enquiry reliability (P0): saved first, routed, never lost when an email fails."""
    import logging
    import sqlite3
    import stat

    import enquiries

    print("Enquiries")
    client = site.app.test_client()
    limiter = site.enquiry_rate_limit
    seen_log = []

    class Capture(logging.Handler):
        def emit(self, record):
            seen_log.append(record.getMessage())

    capture = Capture()
    logging.getLogger("ar_cooling").addHandler(capture)

    def post(body, **kwargs):
        limiter.hits.clear()   # each scenario is a fresh visitor
        return client.post("/enquiry/submit/", json=body, **kwargs)

    def row(reference):
        return enquiries.get(reference) or {}

    pattern = site.REFERENCE_PATTERN
    customer = {"name": "Check Customer", "phone": "+91 90000 11111", "email_address": "check@example.test"}

    # Home page quick enquiry (AMC) -> commercial HVAC & AMC team
    quick = {**customer, "form": "quick", "topic": "AMC", "message": "AMC for 6 split ACs (check)",
             "submission_id": "check-quick-000000001", "source_page": "/"}
    response = post(quick)
    body = response.get_json() or {}
    saved = row(body.get("reference", ""))
    check(response.status_code == 201 and pattern.fullmatch(body.get("reference", "")), "quick enquiry saved with a reference",
          f"{response.status_code} {body}")
    check(saved.get("queue") == "commercial" and saved.get("notify_status") == "sent", "quick AMC enquiry: commercial team, notified",
          f"{saved.get('queue')} {saved.get('notify_status')}")
    check(saved.get("details") == quick["message"] and saved.get("source_page") == "/", "quick enquiry keeps message and page")

    # Double tap / retry with the same submission: one record, same reference
    again = post(quick).get_json() or {}
    check(again.get("reference") == body.get("reference") and again.get("duplicate") is True, "same submission twice: one enquiry, same reference")
    without_id = post({**quick, "submission_id": ""}).get_json() or {}
    check(without_id.get("reference") == body.get("reference"), "identical enquiry again within minutes: recognised, not saved twice")

    with site.app.test_request_context():
        items = site.get_enquiry_items()
    model_key = next((k for k in items if k.startswith("part:") and " TR" in k), None)
    edited = "Rotary compressor 1 TR (Compressors)\nAC brand / model: Voltas 1T (edited by customer)\nQuantity: 2"
    scenarios = [
        # (label, item, category, expected team, extra fields)
        ("compressor model", model_key, "Compressors", "parts",
         {"details": edited, "comments": "Please confirm compatibility, price and availability."}),
        ("repair service", "service:repair", "Repair", "service",
         {"visit_day": "Tomorrow", "visit_time": "Morning (9am–12pm)", "area": "Kukatpally"}),
        ("AMC service", "service:maintenance", "AMC & maintenance", "commercial", {"company": "Check Pvt Ltd"}),
        ("commercial product (VRV)", "product:vrv-vrf-units", "VRV & VRF units", "commercial", {}),
        ("home product (split AC)", "product:split-ac-units", "Split AC units", "service", {}),
        ("no item, spare category", "", "Refrigerant gases", "parts", {}),
        ("Other", "", "Other", "general", {}),
    ]
    for number, (label, item, category, team, extra) in enumerate(scenarios):
        response = post({**customer, "form": "full", "item": item, "category": category, "source_page": "/enquiry/",
                         "submission_id": f"check-full-{number:012d}", **extra})
        reference = (response.get_json() or {}).get("reference", "")
        saved = row(reference)
        check(response.status_code == 201 and saved.get("queue") == team, f"{label}: saved, {team} team",
              f"{response.status_code} {saved.get('queue')}")
        if label == "compressor model":
            check(saved.get("details") == edited and saved.get("enquiring_about") == model_key.split(":", 1)[1],
                  "compressor model: prefilled text with the customer's edits kept")
        if label == "repair service":
            check((saved.get("visit_time") or "").startswith("Tomorrow (") and saved.get("area") == "Kukatpally",
                  "repair: visit time and area kept")

    # Invalid input: refused with field messages, nothing saved
    before = sum(enquiries.counts().values())
    bad = [
        ({"form": "quick", "name": "", "phone": "123", "topic": "Nope", "message": ""}, {"name", "phone", "topic", "message"}),
        ({"form": "full", "name": "X", "phone": "90000 11111", "email_address": "not-an-email", "category": "Made up"}, {"email_address", "category"}),
        ({"form": "full", "name": "X", "phone": "90000 11111", "category": "Repair", "visit_day": "Pick a date", "visit_date": "2001-01-01"}, {"visit_date"}),
        ({"form": "quick", "name": "X" * 500, "phone": "90000 11111", "topic": "Service", "message": "hi"}, {"name"}),
    ]
    for body, fields in bad:
        response = post(body)
        errors = (response.get_json() or {}).get("errors", {})
        check(response.status_code == 400 and fields <= set(errors), f"invalid input refused ({', '.join(sorted(fields))})",
              f"{response.status_code} {sorted(errors)}")
    check(sum(enquiries.counts().values()) == before, "refused enquiries are not saved")

    # Spam and abuse
    trap = post({**quick, "submission_id": "check-trap-0000000001", "_honey": "http://spam.example"})
    check(trap.status_code == 200 and sum(enquiries.counts().values()) == before, "spam trap filled: answered, not saved")
    other_site = post({**quick, "submission_id": "check-cross-000000001"}, headers={"Origin": "https://evil.example"})
    check(other_site.status_code == 403, "post from another website refused", str(other_site.status_code))
    limiter.hits.clear()
    codes = [client.post("/enquiry/submit/", json={**quick, "submission_id": f"check-flood-{n:010d}", "message": f"flood {n}"}).status_code
             for n in range(limiter.limit + 2)]
    check(codes[-1] == 429 and 201 in codes, "flooding from one address is slowed down", str(codes))

    # Email failure after saving: the enquiry stays, marked for retry
    os.environ["AR_NOTIFY_BACKEND"] = "fail"
    response = post({**customer, "form": "full", "item": "service:repair", "category": "Repair",
                     "submission_id": "check-fail-000000001", "comments": "email will fail"})
    os.environ["AR_NOTIFY_BACKEND"] = "log"
    failed_ref = (response.get_json() or {}).get("reference", "")
    failed = row(failed_ref)
    check(response.status_code == 201 and failed.get("notify_status") == "failed" and failed.get("notify_error"),
          "email fails: customer still gets a reference, enquiry kept as failed", f"{response.status_code} {failed.get('notify_status')}")

    # Saving fails (e.g. disk full): no reference, a clear message
    original_save = enquiries.save
    enquiries.save = lambda *a, **k: (_ for _ in ()).throw(sqlite3.OperationalError("disk I/O error"))
    try:
        response = post({**quick, "submission_id": "check-dbfail-00000001", "message": "db down"})
    finally:
        enquiries.save = original_save
    body = response.get_json() or {}
    check(response.status_code == 503 and not body.get("reference") and "call" in body.get("message", "").lower(),
          "save fails: no false confirmation, message points to call/WhatsApp", f"{response.status_code} {body}")

    # Team inboxes: own inbox when set, else the general one
    os.environ["AR_ENQUIRY_INBOX_PARTS"] = "parts-check@example.test"
    try:
        response = post({**customer, "form": "full", "category": "Capacitors", "submission_id": "check-inbox-00000001"})
        parts_to = row((response.get_json() or {}).get("reference", "")).get("notify_to")
        response = post({**customer, "form": "full", "category": "Repair", "submission_id": "check-inbox-00000002"})
        service_to = row((response.get_json() or {}).get("reference", "")).get("notify_to")
    finally:
        os.environ.pop("AR_ENQUIRY_INBOX_PARTS", None)
    check(parts_to == "parts-check@example.test" and service_to == enquiries.DEFAULT_INBOX,
          "parts go to the parts inbox; teams without one use the general inbox", f"{parts_to} / {service_to}")

    # Admin: failures visible and retryable
    username, password = os.environ["AR_ADMIN_USERNAME"], os.environ["AR_ADMIN_PASSWORD"]
    admin = site.app.test_client()
    admin.post("/admin/login", data={"csrf_token": csrf_token(admin.get("/admin/login").get_data(as_text=True)),
                                     "username": username, "password": password})
    dashboard = admin.get("/admin").get_data(as_text=True)
    check("not emailed to the team yet" in dashboard, "admin dashboard flags enquiries whose email failed")
    page = admin.get("/admin/enquiries?status=failed").get_data(as_text=True)
    check(failed_ref in page and "Email failed" in page and "Check Customer" in page, "admin enquiries page lists the failed lead with details")
    check(not tracking_found(page), "admin enquiries page loads no Google tag")
    check(client.get("/admin/enquiries").status_code == 302, "admin enquiries page locked when logged out")
    admin.post(f"/admin/enquiries/{failed_ref}/retry", data={"csrf_token": csrf_token(page)})
    check(row(failed_ref).get("notify_status") == "sent" and row(failed_ref).get("notify_attempts") == 2,
          "Send again delivers the failed email", str(row(failed_ref).get("notify_status")))
    check(admin.post(f"/admin/enquiries/{failed_ref}/retry").status_code == 400, "retry without the security token refused")

    # Without JavaScript: the browser posts the form and lands on the thank-you page
    limiter.hits.clear()
    response = client.post("/enquiry/submit/", data={**customer, "form": "quick", "topic": "Service", "message": "no-js check"})
    check(response.status_code == 303 and "/enquiry/thank-you/?ref=AR-" in response.location, "no-JavaScript post: saved, thank-you page",
          f"{response.status_code} {response.location}")
    thanks = client.get(response.location).get_data(as_text=True)
    reference = response.location.rsplit("=", 1)[-1]
    check(f"<code>{reference}</code>" in thanks, "thank-you page shows the reference")
    check("<code></code>" in client.get("/enquiry/thank-you/?ref=<script>").get_data(as_text=True),
          "thank-you page ignores anything but a real reference")
    response = client.post("/enquiry/submit/", data={"form": "quick", "name": "", "phone": "1"})
    check(response.status_code == 400 and "Call" in response.get_data(as_text=True), "no-JavaScript problem page offers call/WhatsApp")

    # Privacy: nothing personal in the log; the file is private
    logging.getLogger("ar_cooling").removeHandler(capture)
    personal = ("Check Customer", "90000 11111", "check@example.test", "AMC for 6 split ACs", "Kukatpally", "Voltas")
    leaked = [word for word in personal if any(word in line for line in seen_log)]
    check(seen_log and not leaked, "log lines name references and teams only, no customer details", ", ".join(leaked))
    if os.name != "nt":
        mode = stat.S_IMODE(enquiries.db_path().stat().st_mode)
        check(mode == 0o600, "enquiries file readable by the website only (600)", oct(mode))


def check_hvac(site):
    print("HVAC calculators")
    client = site.app.test_client()

    def calc(slug, inputs, mode="quick"):
        response = client.post(f"/api/hvac/calculate/{slug}", json={**{k: str(v) for k, v in inputs.items()}, "_mode": mode})
        body = response.get_json() or {}
        return response.status_code, body

    def value(body, key):
        for output in (body.get("result") or {}).get("outputs", []):
            if output["key"] == key:
                return output["raw"]["value"]
        return None

    def near(actual, expected, tolerance):
        return actual is not None and not isinstance(actual, str) and abs(actual - expected) <= tolerance

    broken = []
    for c in site.hvac.CALCULATORS:
        if client.get(f"/hvac-calculators/{c.slug}/").status_code != 200:
            broken.append(f"{c.slug} page")
        for mode in c.modes:
            status, body = calc(c.slug, c.example, mode)
            if status != 200 or not body.get("ok") or not body.get("html") or not body["result"]["outputs"]:
                broken.append(f"{c.slug} ({mode})")
    check(not broken, f"all {len(site.hvac.CALCULATORS)} calculator pages open and their examples calculate", ", ".join(broken))
    check(client.get("/hvac-calculators/").status_code == 200, "calculator list page opens")
    check(client.get("/hvac-calculators/no-such-calculator/").status_code == 404, "unknown calculator gives 404")

    # Independent reference values (expected numbers are not taken from the code).
    _, body = calc("ac-tonnage", {"load_input": "total", "load": 12000, "load__unit": "BTU_h"})
    check(near(value(body, "tr"), 3516.85, 0.05), "12,000 BTU/h = 1 TR = 3.517 kW")
    _, body = calc("unit-converter", {"quantity": "airflow", "value_airflow": 1000, "value_airflow__unit": "CFM"})
    check(near(value(body, "si"), 0.471947, 1e-5), "1,000 CFM = 0.4719 m³/s")
    _, body = calc("cfm", {"method": "sensible", "sensible": 12000, "sensible__unit": "BTU_h", "dt": 20, "dt__unit": "F"})
    check(near(value(body, "flow") / 0.00047194745, 555.6, 5.6), "CFM = BTU/h ÷ (1.08 × ΔT°F): 12,000 at 20 °F ≈ 556 CFM (±1 %)")
    _, body = calc("chilled-water-flow", {"load": 100, "load__unit": "TR", "dt": 10, "dt__unit": "F"})
    check(near(value(body, "flow") / 6.30901964e-5, 240, 2.4), "GPM = BTU/h ÷ (500 × ΔT°F): 100 TR at 10 °F ≈ 240 GPM (±1 %)")
    _, body = calc("psychrometric", {"in_db": 25, "in_by": "rh", "in_rh": 50, "process": "no", "pressure_by": "altitude", "altitude": 0})
    check(near(value(body, "w"), 9.88, 0.05) and near(value(body, "h"), 50.3, 0.3) and near(value(body, "wb"), 17.9, 0.15),
          "psychrometrics 25 °C / 50 % RH: W 9.88 g/kg, h 50.3 kJ/kg, wet bulb 17.9 °C (ASHRAE chart)")
    _, body = calc("duct-size", {"airflow": 1000, "airflow__unit": "CFM", "method": "friction", "friction": 0.1,
                                 "friction__unit": "inWC_100ft", "shape": "round", "size_step": 5})
    check(near(value(body, "round_exact"), 345, 10), "duct 1,000 CFM at 0.1 in WC/100 ft ≈ 13.6 in round (ASHRAE friction chart)")
    _, body = calc("pipe-friction", {"flow": 100, "flow__unit": "GPM", "pipe": '2"', "material": "steel_pipe", "length": 100})
    check(near(value(body, "velocity"), 2.914, 0.02), "2 in Sch 40 pipe at 100 GPM: 9.56 ft/s (Crane TP-410)")
    _, body = calc("fresh-air", {"people": 20, "area": 150, "rp": 2.5, "ra": 0.3, "ez": 1})
    check(near(value(body, "voz"), 0.095, 1e-6), "ASHRAE 62.1: 20 people × 2.5 + 150 m² × 0.3 = 95 L/s")
    _, body = calc("pump", {"flow": 36, "flow__unit": "m3_h", "head_by": "head", "head": 20, "pump_eff": 90, "motor_eff": 90})
    check(near(value(body, "hydraulic"), 1960.7, 1), "pump hydraulic power ρgQH: 10 L/s at 20 m = 1.96 kW")
    _, body = calc("room-heat-load", site.hvac.BY_SLUG["room-heat-load"].example)
    total, sensible, latent = value(body, "total"), value(body, "sensible"), value(body, "latent")
    check(total and near(sensible + latent, total, 0.01), "room heat load: sensible + latent = total")

    _, body = calc("vrf-system", site.hvac.BY_SLUG["vrf-system"].example)
    check(near(value(body, "ratio"), 44.4 / 45 * 100, 0.01) and near(value(body, "extra"), 7.69, 1e-6)
          and near(value(body, "concentration"), 19.49 / 32.4, 1e-4),
          "VRF: ratio 44.4 ÷ 45 kW, charge 60×54 + 25×110 + 10×170 g, 19.49 kg ÷ 32.4 m³")
    _, first = calc("ac-tonnage", {"load_input": "total", "load": 5})
    _, second = calc("ac-tonnage", {"load_input": "total", "load": 5})
    check(first["result"]["calculation_id"] == second["result"]["calculation_id"], "same inputs give the same calculation ID")
    status, body = calc("ac-tonnage", {"load_input": "total", "load": "-5"})
    check(status == 400 and "load" in (body.get("errors") or {}), "a negative load is refused for that field")
    status, body = calc("ac-tonnage", {"load_input": "total", "load": "abc"})
    check(status == 400 and "load" in (body.get("errors") or {}), "text in a number field is refused")
    response = client.post("/api/hvac/calculate/ac-tonnage", data="not json")
    check(response.status_code == 400, "a request that isn't JSON is refused")

    page = client.get("/hvac-calculators/ac-tonnage/?_calc=1&load_input=total&load=5&load__unit=kW").data.decode()
    check("calc-result" in page and "Required capacity" in page, "a shared result link calculates without JavaScript")
    script = (ROOT / "static" / "js" / "hvac.js").read_text(encoding="utf-8")
    check(not any(factor in script for factor in ("3516", "0.293", "0.4719", "1.08", "9.806")),
          "hvac.js has no formulas or conversion factors (all maths on the server)")
    home = client.get("/").data.decode()
    check("nav-menu-about" in home and 'href="/hvac-calculators/"' in home, "About us menu links to the HVAC calculators")


def check_social(site):
    """Social posts sent by the posting task (API), shown in admin, and their safety rules."""
    import io
    import json
    import logging

    import social_posts

    print("Social posts API and admin")
    client = site.app.test_client()
    token = os.environ["AR_SOCIAL_API_TOKEN"]
    failures_limiter = site.social_auth_failures
    seen_log = []

    class Capture(logging.Handler):
        def emit(self, record):
            seen_log.append(record.getMessage())

    capture = Capture()
    logging.getLogger("ar_cooling").addHandler(capture)

    # Real pictures of the right sizes: the first git post's card and square.
    first = site.get_social_posts()[0]
    card = (ROOT / "static" / "images" / "social" / first["image"]).read_bytes()
    square = (ROOT / "static" / "images" / "social" / "square" / first["image"]).read_bytes()
    png = next((ROOT / "static" / "images").glob("*.png")).read_bytes()
    with site.app.test_request_context():
        targets = site.sitemap_paths()
    target = "/services/repair/" if "/services/repair/" in targets else next(t for t in targets if t.startswith("/services/"))

    def fields(**changes):
        post = {"id": "2030-01-15-1", "date": "2030-01-15", "kind": "service", "target": target,
                "title": "Check post title", "description": "Check post description.", "tag": "AC Service",
                "headline": "Check |headline", "bullets": ["One", "Two", "Three"],
                "caption": "Line one\nLine two", "hashtags": "#arcooling #check", "photo": "services/repair.jpg"}
        post.update(changes)
        return {k: v for k, v in post.items() if v is not None}

    def send(post, card_bytes=card, square_bytes=square, auth=token, card_name="card.jpg", **kwargs):
        failures_limiter.hits.clear()
        headers = {"Authorization": f"Bearer {auth}"} if auth is not None else {}
        data = {"post": json.dumps(post)}
        if card_bytes is not None:
            data["card"] = (io.BytesIO(card_bytes), card_name, "image/jpeg")
        if square_bytes is not None:
            data["square"] = (io.BytesIO(square_bytes), "square.jpg", "image/jpeg")
        return client.post("/api/social/posts", data=data, headers=headers, content_type="multipart/form-data", **kwargs)

    def bearer(auth=token):
        failures_limiter.hits.clear()
        return {"Authorization": f"Bearer {auth}"}

    def server_count():
        return len(social_posts.ids())

    def folder_files():
        return sorted(str(p.relative_to(social_posts.data_dir())) for p in social_posts.data_dir().rglob("*")
                      if p.is_file() and not p.name.startswith("posts.db"))

    # Valid post: live at /go/<id>/ straight away, pictures served as JPEG (AC2, AC3)
    response = send(fields())
    body = response.get_json() or {}
    check(response.status_code == 201 and body.get("share_url", "").endswith("/go/2030-01-15-1/")
          and body.get("ignored") == ["photo"], "valid post saved (201) with its links; drawing-only fields ignored",
          f"{response.status_code} {body}")
    page = client.get("/go/2030-01-15-1/")
    html_text = page.get_data(as_text=True)
    og = re.search(r'property="og:image" content="([^"]+)"', html_text)
    tw = re.search(r'name="twitter:image" content="([^"]+)"', html_text)
    og_url = og.group(1) if og else ""
    check(page.status_code == 200 and og_url == f"{site.SITE_URL}/media/social/2030-01-15-1.jpg"
          and tw and tw.group(1) == og_url, "new post's share page opens with og:image and twitter:image", og_url)
    picture = client.get(og_url.removeprefix(site.SITE_URL))
    check(picture.status_code == 200 and picture.content_type == "image/jpeg"
          and picture.headers.get("X-Content-Type-Options") == "nosniff" and picture.data == card
          and "immutable" in picture.headers.get("Cache-Control", ""),
          "share card served as image/jpeg, nosniff, long cache, same bytes", f"{picture.status_code} {picture.content_type}")
    picture = client.get("/media/social/square/2030-01-15-1.jpg")
    check(picture.status_code == 200 and picture.data == square, "square picture served")
    check(f'location.replace("{target}")' in html_text and f'href="{target}"' in html_text
          and f'rel="canonical" href="{site.SITE_URL}{target}"' in html_text and "noindex, follow" in html_text
          and client.get(target).status_code == 200, "share page: noindex, canonical and redirect to the target page")

    # Tokens (AC4)
    before = server_count()
    for label, auth in (("no token", None), ("wrong token", "x" * 43), ("token prefix", token[:-1])):
        response = send(fields(id="2030-01-16-1", date="2030-01-16"), auth=auth)
        check(response.status_code == 401 and token not in response.get_data(as_text=True), f"{label}: refused (401)",
              str(response.status_code))
    check(client.get("/api/social/posts").status_code == 401, "list without token refused (401)")
    check(server_count() == before, "refused requests save nothing")
    for label, value in (("unset", None), ("31 characters", "y" * 31)):
        if value is None:
            os.environ.pop("AR_SOCIAL_API_TOKEN")
        else:
            os.environ["AR_SOCIAL_API_TOKEN"] = value
        codes = [send(fields(id="2030-01-16-1", date="2030-01-16"), auth=value or token).status_code,
                 client.get("/api/social/posts", headers=bearer(value or token)).status_code,
                 client.delete("/api/social/posts/2030-01-15-1", headers=bearer(value or token)).status_code]
        check(codes == [403, 403, 403] and client.get("/").status_code == 200,
              f"token {label}: API switched off (403), site still works", str(codes))
    os.environ["AR_SOCIAL_API_TOKEN"] = token
    failures_limiter.hits.clear()
    for _ in range(failures_limiter.limit):
        client.get("/api/social/posts", headers={"Authorization": "Bearer wrong"})
    blocked = client.get("/api/social/posts", headers={"Authorization": f"Bearer {token}"}).status_code
    failures_limiter.hits.clear()
    check(blocked == 429, "after 10 wrong tokens the address is blocked, even with the right one (429)", str(blocked))
    wrong_lines = [line for line in seen_log if "wrong token" in line]
    # Exactly "address at time": nothing else fits the pattern, so nothing sent can be in it.
    check(len(wrong_lines) >= failures_limiter.limit
          and all(re.fullmatch(r"Social API: wrong token from [0-9a-fA-F.:]+ at \d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d", line)
                  for line in wrong_lines),
          "each wrong token is logged with address and time only, never what was sent",
          f"{len(wrong_lines)} lines")

    # Field checks (AC5): each refused with its field named, nothing saved
    before, files_before = server_count(), folder_files()
    bad = [
        ({"id": "2026-13-40-1", "date": "2026-13-40"}, "id"), ({"id": "abc"}, "id"),
        ({"id": "2030-01-16-0", "date": "2030-01-16"}, "id"), ({"id": "2030-01-16-1", "date": "2030-01-17"}, "date"),
        ({"id": "2030-01-16-1", "date": "2030-01-16", "kind": "promo"}, "kind"),
        ({"id": "2030-01-16-1", "date": "2030-01-16", "title": "T" * 91}, "title"),
        ({"id": "2030-01-16-1", "date": "2030-01-16", "bullets": ["a", "b", "c", "d"]}, "bullets"),
        ({"id": "2030-01-16-1", "date": "2030-01-16", "caption": "c" * 2201}, "caption"),
    ]
    bad += [({"id": "2030-01-16-1", "date": "2030-01-16", "target": t}, "target")
            for t in ("https://evil.example/", "//evil.example/", "/\\evil.example", "javascript:alert(1)",
                      target.rstrip("/"), target + "?x=1", "/no-such-page/")]
    wrong = []
    for changes, field in bad:
        response = send(fields(**changes))
        errors = (response.get_json() or {}).get("errors", {})
        if response.status_code != 400 or field not in errors:
            wrong.append(f"{changes} -> {response.status_code} {sorted(errors)}")
    check(not wrong, f"{len(bad)} bad ids, dates, kinds, lengths and targets refused (400) by field", "; ".join(wrong[:3]))
    git_id = first["id"]
    response = send(fields(id=git_id, date=git_id[:10]))
    check(response.status_code == 409, "an id already used in git is refused (409)", str(response.status_code))
    response = send(fields())
    check(response.status_code == 409, "sending the same post again is refused (409), no duplicate", str(response.status_code))
    check(server_count() == before and folder_files() == files_before, "refused posts save nothing")

    # Picture checks (AC6)
    padded = card + b"\0" * (social_posts.MAX_PICTURE_BYTES + 1 - len(card))
    pictures = [("PNG named .jpg", png, square), ("text file", b"just some text", square),
                ("card and square swapped", square, card), ("card over 1 MB", padded, square),
                ("square missing", card, None)]
    wrong = []
    for label, card_bytes, square_bytes in pictures:
        response = send(fields(id="2030-01-16-1", date="2030-01-16"), card_bytes, square_bytes)
        if response.status_code != 400:
            wrong.append(f"{label} -> {response.status_code}")
    check(not wrong, "bad pictures refused (PNG, text, swapped sizes, over 1 MB, missing)", "; ".join(wrong))
    response = send(fields(id="2030-01-16-1", date="2030-01-16"),
                    environ_overrides={"CONTENT_LENGTH": str(social_posts.MAX_REQUEST_BYTES + 1)})
    check(response.status_code == 413, "a request declaring over 3 MB is refused before reading (413)", str(response.status_code))
    check(server_count() == before and folder_files() == files_before, "refused pictures save nothing")
    response = send(fields(id="2030-01-16-1", date="2030-01-16", title="<script>alert(1)</script> title"),
                    card_name="../../app.py")
    expected_files = sorted(files_before + ["card/2030-01-16-1.jpg", "square/2030-01-16-1.jpg"])
    check(response.status_code == 201 and folder_files() == expected_files,
          "an uploaded file name like ../../app.py is never used: stored as card/<id>.jpg", f"{folder_files()}")

    # Lists (AC8) and text shown as text
    response = client.get("/api/social/posts", headers=bearer())
    listed = {p["id"]: p["source"] for p in (response.get_json() or {}).get("posts", [])}
    check(response.status_code == 200 and listed.get("2030-01-15-1") == "server" and listed.get(git_id) == "git"
          and len(listed) == len(site.get_social_posts()) + 2, "token list has git and server posts with their source")
    share = client.get("/go/2030-01-16-1/").get_data(as_text=True)
    check("&lt;script&gt;" in share and "<script>alert" not in share, "a title with <script> is shown as plain text on the share page")

    # Content re-import and restart do not touch server posts (AC7)
    result = subprocess.run([sys.executable, str(ROOT / "store.py"), "import", "--replace"],
                            capture_output=True, text=True, cwd=ROOT, env=os.environ.copy())
    check(result.returncode == 0 and client.get("/go/2030-01-15-1/").status_code == 200
          and client.get("/media/social/2030-01-15-1.jpg").status_code == 200,
          "store.py import --replace keeps server posts and pictures", (result.stderr or "")[-200:])

    # Admin pages (AC9)
    check(client.get("/admin/social").status_code == 302, "admin social posts locked when logged out")
    admin = site.app.test_client()
    admin.post("/admin/login", data={"csrf_token": csrf_token(admin.get("/admin/login").get_data(as_text=True)),
                                     "username": os.environ["AR_ADMIN_USERNAME"], "password": os.environ["AR_ADMIN_PASSWORD"]})
    check("Open social posts" in admin.get("/admin").get_data(as_text=True), "admin dashboard links to social posts")
    listing = admin.get("/admin/social").get_data(as_text=True)
    order = [m for m in re.findall(r'href="/admin/social/([^"/]+)"', listing)]
    check(order == sorted(order, reverse=True) and "2030-01-15-1" in order and git_id in order
          and "Server" in listing and "Git" in listing, "admin list: every post, newest first, storage shown")
    check("&lt;script&gt;" in listing and "<script>alert" not in listing, "admin list shows a <script> title as text")
    detail = admin.get("/admin/social/2030-01-15-1").get_data(as_text=True)
    check("/media/social/2030-01-15-1.jpg" in detail and "/media/social/square/2030-01-15-1.jpg" in detail
          and "Line one\nLine two" in detail and "#arcooling #check" in detail
          and "/admin/social/2030-01-15-1/delete" in detail, "admin post page: both pictures, caption, hashtags and a delete form")
    git_detail = admin.get(f"/admin/social/{git_id}").get_data(as_text=True)
    check("view only" in git_detail and "/delete" not in git_detail, "git post page is view-only (no delete button)")
    check(not tracking_found(listing) and not tracking_found(detail), "admin social pages load no Google tag")
    check(admin.post("/admin/social/2030-01-15-1/delete", data={"confirm": "yes"}).status_code == 400,
          "admin delete without the security token refused")
    admin.post("/admin/social/2030-01-15-1/delete", data={"csrf_token": csrf_token(detail)})
    check(client.get("/go/2030-01-15-1/").status_code == 200, "admin delete without the confirmation tick does nothing")
    admin.post("/admin/social/2030-01-15-1/delete", data={"csrf_token": csrf_token(detail), "confirm": "yes"})
    codes = [client.get(p).status_code for p in ("/go/2030-01-15-1/", "/media/social/2030-01-15-1.jpg",
                                                 "/media/social/square/2030-01-15-1.jpg")]
    check(codes == [404, 404, 404], "after admin delete: share page and both pictures give 404", str(codes))
    admin.post(f"/admin/social/{git_id}/delete", data={"csrf_token": csrf_token(detail), "confirm": "yes"})
    check(client.get(f"/go/{git_id}/").status_code == 200, "a git post cannot be deleted from the admin")

    # Token delete (AC10)
    response = client.delete("/api/social/posts/2030-01-16-1", headers=bearer())
    check(response.status_code == 200 and client.get("/go/2030-01-16-1/").status_code == 404,
          "token delete removes a server post", str(response.status_code))
    response = client.delete(f"/api/social/posts/{git_id}", headers=bearer())
    check(response.status_code == 403 and client.get(f"/go/{git_id}/").status_code == 200,
          "token delete refuses a git post (403)", str(response.status_code))
    check(client.delete("/api/social/posts/2030-01-17-1", headers=bearer()).status_code == 404, "token delete of an unknown id gives 404")
    check(send(fields(id="2030-01-16-1", date="2030-01-16")).status_code == 409, "a deleted id can never be used again (409)")

    # Log (AC11): ids only
    logging.getLogger("ar_cooling").removeHandler(capture)
    check(any("Social post created 2030-01-15-1" in line for line in seen_log)
          and any("Social post deleted 2030-01-16-1" in line for line in seen_log)
          and not any(token in line or "\ufffd" in line or "JFIF" in line for line in seen_log),
          "log names post ids, never the token or picture data")

    # Nightly backup: dated copies, only the newest kept, pictures hard-linked
    send(fields(id="2030-01-18-1", date="2030-01-18"))
    import sqlite3
    # Next to the live social folder (same disk), so hard links work; removed afterwards.
    with tempfile.TemporaryDirectory(prefix="ar-backup-", dir=social_posts.data_dir().parent) as temp_dir:
        backups = Path(temp_dir)
        for day in ("2030-02-01", "2030-02-02", "2030-02-03"):
            count = social_posts.backup(backups, keep=2, today=date.fromisoformat(day))
        kept = sorted(p.name for p in backups.iterdir())
        copy = backups / "2030-02-03"
        conn = sqlite3.connect(copy / "posts.db")
        try:
            copied = {row[0] for row in conn.execute("SELECT id FROM social_posts")}
        finally:
            conn.close()   # Windows cannot delete the folder while the file is open
        linked = (copy / "card" / "2030-01-18-1.jpg").read_bytes() == card
        if os.name != "nt":
            linked = linked and (copy / "card" / "2030-01-18-1.jpg").stat().st_ino == social_posts.picture_file("2030-01-18-1", "card").stat().st_ino
    check(kept == ["2030-02-02", "2030-02-03"] and copied == social_posts.ids() and count == len(copied) and linked,
          "backup: dated copy of posts and pictures (hard links), only the newest 2 kept", f"{kept} {copied}")
    check(not backups.exists(), "backup test folder removed afterwards")
    for option in ("--keep", "--date"):
        result = subprocess.run([sys.executable, str(ROOT / "social_posts.py"), "backup", str(backups), option],
                                capture_output=True, text=True, timeout=60)
        check(result.returncode == 2 and "Traceback" not in result.stderr and "social_posts.py backup" in result.stdout
              and not backups.exists(), f"backup {option} with no value: usage text, no traceback, nothing made",
              f"{result.returncode} {result.stderr[-200:]}")


def check_social_client():
    """tools/social_api.py sends the token only over https (or to this computer), and never
    passes it on through a redirect. Uses a tiny local server; nothing leaves this computer."""
    import http.server
    import threading

    import social_api

    print("Social posts sending tool")
    refused = ["http://arcooling.in", "http://140.245.253.10", "HTTP://arcooling.in", "ftp://arcooling.in",
               "arcooling.in", "https://", "http://localhost.evil.example", "http://127.0.0.1.evil.example",
               "http://localhost@evil.example", "http://10.0.0.1:8080"]
    allowed = ["https://arcooling.in", "https://arcooling.in/", "http://127.0.0.1:8080", "http://localhost:5000",
               "http://[::1]:8080"]
    wrongly = []
    for url in refused:
        try:
            social_api.check_url(url)
            wrongly.append(f"allowed {url}")
        except social_api.ApiError:
            pass
    for url in allowed:
        try:
            social_api.check_url(url)
        except social_api.ApiError:
            wrongly.append(f"refused {url}")
    check(not wrongly, "only https:// (or http to 127.0.0.1 / localhost / [::1]) is accepted", ", ".join(wrongly))

    saved_env = {k: os.environ.get(k) for k in ("AR_SOCIAL_API_URL", "AR_SOCIAL_API_TOKEN")}
    os.environ["AR_SOCIAL_API_TOKEN"] = secrets.token_urlsafe(32)
    os.environ["AR_SOCIAL_API_URL"] = "http://arcooling.in"
    try:
        social_api.list_posts()
        sent_over_http = True
    except social_api.ApiError as error:
        sent_over_http = False
        message = str(error)
    check(not sent_over_http and os.environ["AR_SOCIAL_API_TOKEN"] not in message,
          "a plain http:// address is refused before anything is sent")

    # A local server that answers every request with a redirect and records what reaches it.
    seen = []

    class Redirecting(http.server.BaseHTTPRequestHandler):
        def answer(self):
            seen.append((self.command, self.path, self.headers.get("Authorization")))
            self.send_response(301 if self.path.startswith("/api/") else 200)
            self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/moved/api/social/posts")
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        do_GET = do_POST = do_DELETE = answer

        def log_message(self, *args):   # keep the check output tidy
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Redirecting)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    os.environ["AR_SOCIAL_API_URL"] = f"http://127.0.0.1:{server.server_port}"
    # The tool's own redirect rule, without any proxy set on this computer in the way.
    real_opener = social_api.OPENER
    social_api.OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), social_api.NoRedirects)
    results = []
    pictures = tempfile.TemporaryDirectory(prefix="ar-client-")
    card, square = Path(pictures.name) / "card.jpg", Path(pictures.name) / "square.jpg"
    for picture in (card, square):
        picture.write_bytes(b"\xff\xd8\xff\xd9")   # stand-ins: the server here never reads them
    try:
        for name, call in (("send", lambda: social_api.send({"id": "x"}, card, square)),
                           ("list", social_api.list_posts), ("delete", lambda: social_api.delete("2030-01-01-1"))):
            try:
                call()
                results.append(f"{name}: no error")
            except social_api.ApiError as error:
                if "redirect" not in str(error) or os.environ["AR_SOCIAL_API_TOKEN"] in str(error):
                    results.append(f"{name}: {error}")
    finally:
        social_api.OPENER = real_opener
        pictures.cleanup()
        server.shutdown()
        server.server_close()
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    check(not results and len(seen) == 3 and not any(path.startswith("/moved/") for _, path, _ in seen)
          and [method for method, _, _ in seen] == ["POST", "GET", "DELETE"],
          "a redirect is an error: not followed, token not sent on, a POST never turns into a GET",
          f"{results} {seen and [(m, p) for m, p, _ in seen]}")
    check(any(isinstance(h, social_api.NoRedirects) for h in real_opener.handlers),
          "the tool's opener uses the no-redirect rule")


def check_static_build(site):
    print("Static build (GitHub Pages)")
    result = subprocess.run([sys.executable, str(ROOT / "tools" / "build_static.py")],
                            capture_output=True, text=True, cwd=ROOT)
    last_line = (result.stdout.strip().splitlines() or [""])[-1]
    check(result.returncode == 0, "build, internal link and sitemap check", (result.stderr or result.stdout).strip()[-300:])
    if result.returncode != 0:
        return
    print(f"        {last_line}")
    # Both use a fresh database filled from data/, so the page lists must be the same.
    # Only addresses are compared, not lastmod, so a run across midnight cannot fail.
    built_robots = (ROOT / "_site" / "robots.txt").read_bytes().decode("utf-8")
    check(built_robots == ROBOTS_TEMPLATE.format(site=site.SITE_URL), "built robots.txt matches the app")
    built = sitemap_entries((ROOT / "_site" / "sitemap.xml").read_bytes()) or []
    served = sitemap_entries(site.app.test_client().get("/sitemap.xml").data) or []
    check(built and {loc for loc, _ in built} == {loc for loc, _ in served},
          f"built sitemap.xml lists the same {len(built)} pages as the app")
    # Server-created posts exist only on the live server, never in the GitHub Pages copy.
    built_go = {p.name for p in (ROOT / "_site" / "go").iterdir()} if (ROOT / "_site" / "go").is_dir() else set()
    check(built_go == {p["id"] for p in site.get_social_posts()}, f"static build has share pages for the {len(built_go)} git posts only")


def fetch(url):
    """GET a URL: (status, content type, body, final URL after redirects).
    Certificate, DNS or connection problems raise."""
    request = urllib.request.Request(url, headers={"User-Agent": "ar-check"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, response.headers.get("Content-Type", ""), response.read(), response.geturl()
    except urllib.error.HTTPError as error:
        return error.code, error.headers.get("Content-Type", ""), b"", error.geturl()


def check_live(site, base_url):
    """Pages and files on the live server. base_url is where to ask (normally the live
    site); the addresses inside sitemap.xml and robots.txt must always be LIVE_URL.
    The live page list is not compared with data/: admin edits make it differ on purpose."""
    print(f"Live site ({base_url})")
    paths = ["/", "/services/", "/products/", "/parts/", "/parts/compressors/", "/enquiry/", "/admin/login",
             "/sitemap.xml", "/robots.txt", "/favicon.ico"]
    paths += [f"/go/{p['id']}/" for p in site.get_social_posts()]
    bad, files = [], {}
    for path in paths:
        try:
            status, content_type, body, _ = fetch(base_url + path)
        except Exception as error:
            bad.append(f"{path} -> {error}")
            continue
        if status != 200:
            bad.append(f"{path} -> {status}")
        else:
            files[path] = (content_type, body)
    check(not bad, f"{len(paths)} live pages and files", "; ".join(bad[:5]))

    content_type, body = files.get("/robots.txt", ("", b""))
    check(content_type.startswith("text/plain") and body.decode("utf-8", "replace") == ROBOTS_TEMPLATE.format(site=LIVE_URL),
          "live robots.txt has the expected text")

    content_type, body = files.get("/sitemap.xml", ("", b""))
    entries = sitemap_entries(body) or []
    check("xml" in content_type and bool(entries), f"live sitemap.xml is a valid sitemap ({len(entries)} pages)")
    if entries:
        locs = [loc for loc, _ in entries]
        bad = bad_locs(locs, LIVE_URL)
        check(not bad, "live sitemap addresses are full, end with /, no admin, share or thank-you pages",
              "; ".join(bad[:5]))
        not_ok = []
        for loc in locs:   # one after the other, so the small server is never rushed
            path = loc.removeprefix(LIVE_URL)
            try:
                status = fetch(base_url + path)[0]
            except Exception as error:
                status = error
            if status != 200:
                not_ok.append(f"{path} -> {status}")
        check(not not_ok, f"all {len(locs)} live sitemap pages open", "; ".join(not_ok[:5]))

    content_type, body = files.get("/favicon.ico", ("", b""))
    check(content_type.startswith("image/") and body == favicon_bytes(), "live /favicon.ico is the site icon")

    # The live dashboard needs a login, and this check never uses the real password; the
    # local admin check covers the dashboard and edit templates.
    home = files.get("/", ("", b""))[1].decode("utf-8", "replace")
    login = files.get("/admin/login", ("", b""))[1].decode("utf-8", "replace")
    check(tag_count(home) == 1, "live home page loads the Google tag once", f"{tag_count(home)} found")
    check("/admin/login" in files and not tracking_found(login), "live /admin/login loads no Google tag",
          ", ".join(tracking_found(login)) or "page missing")

    if base_url == LIVE_URL:
        try:
            status, _, _, final_url = fetch("https://www.arcooling.in/robots.txt")
        except Exception as error:
            status, final_url = error, ""
        check(status == 200 and final_url == LIVE_URL + "/robots.txt",
              "www.arcooling.in redirects to the main address", f"{status} {final_url}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--live", action="store_true", help=f"also check {LIVE_URL}")
    parser.add_argument("--live-url", default=LIVE_URL, metavar="URL",
                        help="where the live check asks (e.g. http://127.0.0.1:8080 to try it on a local serve.py)")
    parser.add_argument("--skip-build", action="store_true", help="skip the static build (faster)")
    args = parser.parse_args()

    site, build_static = load_app()
    with site.app.test_request_context():
        check_pages(site, build_static)
        check_seo_files(site, build_static)
    check_admin(site)
    check_enquiries(site)
    check_hvac(site)
    check_social(site)
    check_social_client()
    if not args.skip_build:
        check_static_build(site)
    if args.live:
        check_live(site, args.live_url.rstrip("/"))

    print(f"\n{'ALL CHECKS PASSED' if not failures else f'{len(failures)} CHECK(S) FAILED: ' + '; '.join(failures)}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
