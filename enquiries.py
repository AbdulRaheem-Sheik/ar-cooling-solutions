"""Customer enquiries: saved first, then emailed to the right team.

Every enquiry that passes the checks in app.py is written to its own SQLite file before any
email is attempted, so a lead is never lost because an email failed. The notification result
(sent / failed, how many tries, the last error) is kept with the enquiry; failures show on
the admin Enquiries page, where they can be sent again.

The enquiries file holds customers' personal details, so it is kept apart from the content
database (store.py), which gets exported to git. It is readable only by the website's own
user (mode 600), and nothing here writes names, phone numbers, emails or messages to the log:
log lines carry only the reference, the team and the result.

    Where: AR_ENQUIRIES_DB_PATH, or else enquiries.db next to the content database
    (AR_DATABASE_PATH; /var/lib/ar-cooling/ on the server), or else instance/enquiries.db.

How notifications are sent (AR_NOTIFY_BACKEND):
    formsubmit  (default) the server posts the enquiry to FormSubmit, which emails it, as the
                browser used to. No password needed; each new recipient address has to be
                activated once by clicking FormSubmit's confirmation email.
    smtp        the server sends the email itself through a mailbox (e.g. Zoho):
                AR_SMTP_HOST, AR_SMTP_PORT (465), AR_SMTP_USER, AR_SMTP_PASSWORD, AR_SMTP_FROM.
    log         nothing is emailed; the log notes that a notification would have gone out.
                For running the site on your own PC and for tests.
    fail        every notification fails. Only for testing the recovery path.

Command line (run with the same environment as the website):
    python enquiries.py list [--failed]     # recent enquiries (reference, team, status only)
    python enquiries.py retry               # send again every notification that failed
"""

import hashlib
import json
import logging
import os
import smtplib
import sqlite3
import sys
import urllib.error
import urllib.request
from contextlib import closing
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DB_PATH = BASE_DIR / "instance" / "enquiries.db"
IST = timezone(timedelta(hours=5, minutes=30))   # references and "today" follow Indian time

log = logging.getLogger("ar_cooling.enquiries")

# The teams an enquiry can go to. Each has its own inbox setting; any team without one uses
# the general enquiries inbox, and the email subject always names the team.
QUEUES = {
    "parts": {"label": "Spare parts", "env": "AR_ENQUIRY_INBOX_PARTS"},
    "service": {"label": "Service & installation", "env": "AR_ENQUIRY_INBOX_SERVICE"},
    "commercial": {"label": "Commercial HVAC & AMC", "env": "AR_ENQUIRY_INBOX_COMMERCIAL"},
    "general": {"label": "General", "env": "AR_ENQUIRY_INBOX_GENERAL"},
}
DEFAULT_INBOX = "enquiry@arcooling.in"

# The same enquiry sent twice within this window (double tap, or a retry after a dropped
# connection without its submission ID) is recognised and not saved again.
DUPLICATE_WINDOW = timedelta(minutes=15)

SCHEMA = """
CREATE TABLE IF NOT EXISTS enquiries (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    reference       TEXT NOT NULL UNIQUE,
    submission_id   TEXT UNIQUE,
    fingerprint     TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    form            TEXT NOT NULL,
    enquiry_type    TEXT NOT NULL,
    queue           TEXT NOT NULL,
    enquiring_about TEXT NOT NULL,
    item_key        TEXT,
    category        TEXT,
    source_page     TEXT,
    name            TEXT NOT NULL,
    phone           TEXT NOT NULL,
    email           TEXT,
    company         TEXT,
    area            TEXT,
    visit_time      TEXT,
    details         TEXT,
    comments        TEXT,
    notify_status   TEXT NOT NULL DEFAULT 'pending',
    notify_attempts INTEGER NOT NULL DEFAULT 0,
    notify_error    TEXT,
    notified_at     TEXT,
    notify_to       TEXT
);
CREATE INDEX IF NOT EXISTS enquiries_fingerprint ON enquiries (fingerprint, created_at);
CREATE INDEX IF NOT EXISTS enquiries_status ON enquiries (notify_status);
"""

# Row labels for the team's email, in the order the team reads them (call-back details first).
EMAIL_ROWS = (
    ("reference", "Reference"),
    ("queue_label", "Team"),
    ("type_label", "Enquiry type"),
    ("enquiring_about", "Enquiring about"),
    ("name", "Name"),
    ("phone", "Mobile"),
    ("area", "Area / locality"),
    ("visit_time", "Preferred visit time"),
    ("category", "Category"),
    ("details", "Details"),
    ("comments", "Comments"),
    ("email", "Email address"),
    ("company", "Company"),
    ("source_page", "Page"),
    ("received", "Received"),
)
TYPE_LABELS = {"product": "Product", "service": "Service", "spare": "Spare part", "general": "General"}
FORM_LABELS = {"quick": "Quick enquiry (home page)", "full": "Enquiry form"}

_ready = set()


def db_path():
    """AR_ENQUIRIES_DB_PATH if set; otherwise next to the content database (AR_DATABASE_PATH),
    a folder the website can already write to on the server; otherwise instance/."""
    if os.environ.get("AR_ENQUIRIES_DB_PATH"):
        return Path(os.environ["AR_ENQUIRIES_DB_PATH"])
    if os.environ.get("AR_DATABASE_PATH"):
        return Path(os.environ["AR_DATABASE_PATH"]).with_name("enquiries.db")
    return DEFAULT_DB_PATH


def _now():
    return datetime.now(timezone.utc)


def connect():
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not path.exists()
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    if new_file:
        try:
            os.chmod(path, 0o600)   # customer details: only the website's own user may read them
        except OSError:
            pass   # Windows: file permissions work differently; the folder is private anyway
    if path not in _ready:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
        conn.commit()
        _ready.add(path)
    return conn


def queue_label(queue):
    return QUEUES.get(queue, QUEUES["general"])["label"]


def queue_inbox(queue):
    """Where a team's enquiries are emailed: its own inbox if set, else the general one."""
    setting = QUEUES.get(queue, QUEUES["general"])["env"]
    return (os.environ.get(setting) or os.environ.get("AR_ENQUIRY_INBOX_GENERAL") or DEFAULT_INBOX).strip()


def fingerprint(enquiry):
    """What makes two submissions "the same enquiry": who sent it and what they asked."""
    phone_digits = "".join(ch for ch in enquiry["phone"] if ch.isdigit())
    parts = [enquiry["form"], enquiry["queue"], enquiry["enquiring_about"], enquiry["name"].lower(),
             phone_digits, enquiry.get("details") or "", enquiry.get("comments") or ""]
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def _next_reference(conn, when):
    """AR-YYMMDD-NNNN: the date in India and that day's running number (0001, 0002, ...)."""
    day = when.astimezone(IST).strftime("%y%m%d")
    prefix = f"AR-{day}-"
    row = conn.execute(
        "SELECT reference FROM enquiries WHERE reference LIKE ? ORDER BY reference DESC LIMIT 1", (prefix + "%",)
    ).fetchone()
    number = int(row["reference"].rsplit("-", 1)[1]) + 1 if row else 1
    return f"{prefix}{number:04d}"


FIELDS = ("form", "enquiry_type", "queue", "enquiring_about", "item_key", "category", "source_page",
          "name", "phone", "email", "company", "area", "visit_time", "details", "comments")


def save(enquiry, submission_id=None):
    """Save a checked enquiry. Returns (row, created): created is False when this exact
    submission (same submission ID, or same content within DUPLICATE_WINDOW) is already saved,
    and the earlier row is returned instead, so a double tap gives the customer one reference."""
    now = _now()
    content_print = fingerprint(enquiry)
    with closing(connect()) as conn:
        conn.execute("BEGIN IMMEDIATE")   # one writer at a time, so reference numbers never clash
        try:
            existing = None
            if submission_id:
                existing = conn.execute("SELECT * FROM enquiries WHERE submission_id = ?", (submission_id,)).fetchone()
            if existing is None:
                since = (now - DUPLICATE_WINDOW).isoformat(timespec="seconds")
                existing = conn.execute(
                    "SELECT * FROM enquiries WHERE fingerprint = ? AND created_at >= ? ORDER BY id DESC LIMIT 1",
                    (content_print, since),
                ).fetchone()
            if existing is not None:
                conn.rollback()
                return dict(existing), False
            reference = _next_reference(conn, now)
            values = [enquiry.get(name) or None for name in FIELDS]
            conn.execute(
                f"INSERT INTO enquiries (reference, submission_id, fingerprint, created_at, {', '.join(FIELDS)}) "
                f"VALUES (?, ?, ?, ?, {', '.join('?' * len(FIELDS))})",
                [reference, submission_id or None, content_print, now.isoformat(timespec="seconds"), *values],
            )
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        row = conn.execute("SELECT * FROM enquiries WHERE reference = ?", (reference,)).fetchone()
    log.info("Enquiry %s saved (team: %s)", reference, row["queue"])
    return dict(row), True


def get(reference):
    with closing(connect()) as conn:
        row = conn.execute("SELECT * FROM enquiries WHERE reference = ?", (reference,)).fetchone()
    return dict(row) if row else None


def recent(limit=200, status=None):
    query, args = "SELECT * FROM enquiries", []
    if status:
        query += " WHERE notify_status = ?"
        args.append(status)
    query += " ORDER BY id DESC LIMIT ?"
    args.append(limit)
    with closing(connect()) as conn:
        return [dict(row) for row in conn.execute(query, args)]


def counts():
    """How many enquiries are in each notification state, e.g. {"sent": 12, "failed": 1}."""
    with closing(connect()) as conn:
        return {row[0]: row[1] for row in conn.execute("SELECT notify_status, COUNT(*) FROM enquiries GROUP BY notify_status")}


# ---- Notifications ---------------------------------------------------------------------

class NotifyError(Exception):
    """A notification could not be delivered. The message is safe to store and show: it
    never contains the customer's details."""


def backend():
    return (os.environ.get("AR_NOTIFY_BACKEND") or "formsubmit").strip().lower()


def site_url():
    return os.environ.get("AR_SITE_URL", "https://arcooling.in").rstrip("/")


def email_rows(row):
    """The enquiry as (label, text) rows for the team's email. Empty optional rows say
    "Not given" so every email has the same shape."""
    received = datetime.fromisoformat(row["created_at"]).astimezone(IST).strftime("%d %b %Y, %I:%M %p IST")
    values = dict(row)
    values.update(
        queue_label=queue_label(row["queue"]),
        type_label=f"{TYPE_LABELS.get(row['enquiry_type'], 'General')} · {FORM_LABELS.get(row['form'], row['form'])}",
        source_page=site_url() + row["source_page"] if row.get("source_page") else "Not given",
        received=received,
    )
    return [(label, values.get(key) or "Not given") for key, label in EMAIL_ROWS]


def email_subject(row):
    return f"[{queue_label(row['queue'])}] New enquiry {row['reference']}: {row['enquiring_about']}"


def _send_formsubmit(row, to):
    payload = {
        "_subject": email_subject(row),
        "_template": "table",
        "_captcha": "false",
    }
    payload.update(email_rows(row))
    if row.get("email"):
        payload["_replyto"] = row["email"]   # Reply goes straight to the customer
    request = urllib.request.Request(
        f"https://formsubmit.co/ajax/{to}",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            # FormSubmit only accepts forms sent from a web page; these say which site.
            "Origin": site_url(),
            "Referer": site_url() + "/enquiry/",
            "User-Agent": "ar-cooling-website",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            result = json.loads(response.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as error:
        raise NotifyError(f"FormSubmit answered HTTP {error.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise NotifyError(f"Could not reach FormSubmit ({type(error).__name__})") from None
    except ValueError:
        raise NotifyError("FormSubmit sent an unreadable answer") from None
    if str(result.get("success")).lower() != "true":
        # FormSubmit's own message, e.g. that the inbox still needs activating. It describes
        # the inbox, not the customer, but keep it short.
        raise NotifyError(f"FormSubmit refused: {str(result.get('message') or 'no reason given')[:160]}")


def _send_smtp(row, to):
    host = os.environ.get("AR_SMTP_HOST")
    user = os.environ.get("AR_SMTP_USER")
    password = os.environ.get("AR_SMTP_PASSWORD")
    sender = os.environ.get("AR_SMTP_FROM") or user
    if not (host and user and password and sender):
        raise NotifyError("Email (SMTP) settings are incomplete")
    message = EmailMessage()
    message["Subject"] = email_subject(row)
    message["From"] = sender
    message["To"] = to
    if row.get("email"):
        message["Reply-To"] = row["email"]
    width = max(len(label) for label, _ in EMAIL_ROWS)
    message.set_content("\n".join(f"{label:<{width}}  {text}" for label, text in email_rows(row)) + "\n")
    port = int(os.environ.get("AR_SMTP_PORT") or 465)
    try:
        if port == 465:
            server = smtplib.SMTP_SSL(host, port, timeout=15)
        else:
            server = smtplib.SMTP(host, port, timeout=15)
            server.starttls()
        with server:
            server.login(user, password)
            server.send_message(message)
    except smtplib.SMTPAuthenticationError:
        raise NotifyError("The mailbox refused the email login") from None
    except (smtplib.SMTPException, OSError) as error:
        raise NotifyError(f"Could not send the email ({type(error).__name__})") from None


def _send_log(row, to):
    log.info("Enquiry %s: notification not emailed (AR_NOTIFY_BACKEND=log), team %s", row["reference"], row["queue"])


def _send_fail(row, to):
    raise NotifyError("Test setting: notifications are switched to fail (AR_NOTIFY_BACKEND=fail)")


BACKENDS = {"formsubmit": _send_formsubmit, "smtp": _send_smtp, "log": _send_log, "fail": _send_fail}


def notify(reference):
    """Email the team about a saved enquiry and record the result. Returns True when sent.
    Never raises for a delivery problem: the enquiry is already safe in the database."""
    row = get(reference)
    if row is None:
        return False
    if row["notify_status"] == "sent":
        return True
    to = queue_inbox(row["queue"])
    sender = BACKENDS.get(backend())
    try:
        if sender is None:
            raise NotifyError(f"Unknown AR_NOTIFY_BACKEND '{backend()}'")
        sender(row, to)
    except NotifyError as error:
        status, error_text = "failed", str(error)
    except Exception as error:   # a bug must not cost the lead: record it like any failure
        status, error_text = "failed", f"Unexpected error ({type(error).__name__})"
    else:
        status, error_text = "sent", None
    with closing(connect()) as conn:
        conn.execute(
            "UPDATE enquiries SET notify_status = ?, notify_attempts = notify_attempts + 1, notify_error = ?, "
            "notified_at = CASE WHEN ? = 'sent' THEN ? ELSE notified_at END, notify_to = ? WHERE reference = ?",
            (status, error_text, status, _now().isoformat(timespec="seconds"), to, reference),
        )
        conn.commit()
    if status == "sent":
        log.info("Enquiry %s: %s team notified (%s)", reference, row["queue"], backend())
    else:
        log.warning("Enquiry %s saved but its email FAILED (team %s): %s. Retry from /admin/enquiries.",
                    reference, row["queue"], error_text)
    return status == "sent"


def retry_failed(limit=50):
    """Send again every enquiry whose email failed (or never went). Returns (sent, still_failed)."""
    with closing(connect()) as conn:
        references = [r[0] for r in conn.execute(
            "SELECT reference FROM enquiries WHERE notify_status != 'sent' ORDER BY id LIMIT ?", (limit,))]
    sent = sum(1 for reference in references if notify(reference))
    return sent, len(references) - sent


def _cli(argv):
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        from dotenv import load_dotenv
        load_dotenv(BASE_DIR / ".env")
    except ImportError:
        pass
    command = argv[1] if len(argv) > 1 else "list"
    if command == "retry":
        sent, failed = retry_failed()
        print(f"Sent {sent}; still failing {failed}.")
        return 1 if failed else 0
    if command == "list":
        status = "failed" if "--failed" in argv else None
        for row in recent(50, status):
            print(f"{row['reference']}  {row['created_at']}  {queue_label(row['queue']):<24} {row['notify_status']}"
                  f"{'  (' + row['notify_error'] + ')' if row['notify_error'] else ''}")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(_cli(sys.argv))
