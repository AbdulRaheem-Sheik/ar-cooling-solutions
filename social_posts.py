"""Social media posts created on the server (the daily posting task sends them over HTTPS).

Older posts stay in git (data/social/posts.json, pictures in static/images/social/) and are
never touched here. New posts arrive through the token-protected API in app.py
(POST /api/social/posts) and are kept in their own folder, apart from the code (which is reset
on every update) and apart from the content database (which `store.py import --replace` wipes):

    <folder>/posts.db           the posts' text (SQLite)
    <folder>/card/<id>.jpg      1200x630 share card (X, Facebook, LinkedIn link preview)
    <folder>/square/<id>.jpg    1080x1080 picture (Instagram)

    Where: AR_SOCIAL_DIR, or else a "social" folder next to the content database
    (AR_DATABASE_PATH; /var/lib/ar-cooling/social on the server), or else instance/social.

Nothing is created until the first post is saved or listed, so the static build never makes
folders. Log lines carry post ids only (never the token or picture data); app.py logs a
wrong token with the address and time only.

Command line (run with the same environment as the website):
    python social_posts.py list                         # posts saved on this server
    python social_posts.py backup <folder> [--keep 7]   # dated copy of posts and pictures
"""

import json
import logging
import os
import re
import secrets
import shutil
import sqlite3
import struct
import sys
from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path
from typing import NamedTuple

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DIR = BASE_DIR / "instance" / "social"

log = logging.getLogger("ar_cooling.social")

# YYYY-MM-DD-N: the post's date and its slot that day (1 to 9).
ID_PATTERN = re.compile(r"(\d{4}-\d{2}-\d{2})-([1-9])")
KINDS = ("service", "sales", "spare parts")
# Longest text allowed in each field. The caption limit is Instagram's.
LIMITS = {"title": 90, "description": 200, "tag": 30, "headline": 90, "bullet": 80,
          "caption": 2200, "hashtags": 300}
MAX_BULLETS = 3
CARD_SIZE = (1200, 630)      # the share page tells the networks 1200x630
SQUARE_SIZE = (1080, 1080)
MAX_PICTURE_BYTES = 1024 * 1024
# Whole upload: two pictures plus the text. serve.py gives the same limit to Waitress, so a
# bigger request is refused before it is read into memory.
MAX_REQUEST_BYTES = 3 * 1024 * 1024

TEXT_FIELDS = ("title", "description", "tag", "headline", "caption", "hashtags")
REQUIRED = ("title", "description")
KNOWN_FIELDS = {"id", "date", "kind", "target", "bullets", *TEXT_FIELDS}

SCHEMA = """
CREATE TABLE IF NOT EXISTS social_posts (
    id          TEXT PRIMARY KEY,
    date        TEXT NOT NULL,
    kind        TEXT NOT NULL,
    target      TEXT NOT NULL,
    title       TEXT NOT NULL,
    description TEXT NOT NULL,
    tag         TEXT,
    headline    TEXT,
    bullets     TEXT,            -- JSON list of up to 3 lines
    caption     TEXT,
    hashtags    TEXT,
    created_at  TEXT NOT NULL
);
-- A deleted post's id is never used again: X, Facebook and LinkedIn keep showing the old
-- card for an address they have already read.
CREATE TABLE IF NOT EXISTS deleted_ids (
    id         TEXT PRIMARY KEY,
    deleted_at TEXT NOT NULL
);
"""
COLUMNS = ("id", "date", "kind", "target", "title", "description", "tag", "headline", "bullets",
           "caption", "hashtags")

_ready = set()


class DuplicateId(Exception):
    """The id is already used by a post in git, on the server, or by a deleted post."""


def data_dir():
    """AR_SOCIAL_DIR if set; otherwise next to the content database (AR_DATABASE_PATH), a
    folder the website can already write to on the server; otherwise instance/social."""
    if os.environ.get("AR_SOCIAL_DIR"):
        return Path(os.environ["AR_SOCIAL_DIR"])
    if os.environ.get("AR_DATABASE_PATH"):
        return Path(os.environ["AR_DATABASE_PATH"]).parent / "social"
    return DEFAULT_DIR


def db_path():
    return data_dir() / "posts.db"


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect():
    folder = data_dir()
    for sub in ("card", "square"):
        (folder / sub).mkdir(parents=True, exist_ok=True)
    path = db_path()
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    if path not in _ready:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
        conn.commit()
        _ready.add(path)
    return conn


# ---- Checking a new post -------------------------------------------------------------------

def clean_text(value, limit, multiline=False):
    """Trimmed text with control characters removed (newlines kept in multi-line boxes).
    Returns (text, too_long). Shared with the enquiry checks in app.py."""
    text = str(value or "")
    allowed = "\n" if multiline else ""
    text = "".join(ch for ch in text if ch >= " " or ch in allowed).strip()
    return text, len(text) > limit


def valid_id(post_id):
    """True for a well-formed id on a real calendar date (2026-13-40-1 is not)."""
    match = ID_PATTERN.fullmatch(str(post_id or ""))
    if not match:
        return False
    try:
        date.fromisoformat(match[1])
    except ValueError:
        return False
    return True


class PostCheck(NamedTuple):
    post: dict          # the cleaned post, ready to save (only known fields)
    errors: dict        # field -> plain-English message; empty when everything is fine
    duplicate: bool     # the id is already used (the API answers 409)
    ignored: list       # names of extra fields that were left out (e.g. drawing settings)


def check_post(data, allowed_targets, taken_ids):
    """Check a post sent by the posting task. Pure: nothing is saved here.

    allowed_targets: the site's own public pages (paths with a trailing slash). A target is
    accepted only if it is exactly one of them, so a post can never send visitors elsewhere.
    taken_ids: ids already used in git, on the server, or by a deleted post."""
    errors, post = {}, {}

    post_id = str(data.get("id") or "")
    duplicate = False
    if not valid_id(post_id):
        errors["id"] = "The id must look like 2026-12-29-1: a real date, then the post's number that day (1 to 9)."
    elif post_id in taken_ids:
        errors["id"] = "This id is already used (by a post in git, on the server, or a deleted post). Use a new id."
        duplicate = True
    post["id"] = post_id

    post_date = str(data.get("date") or "")
    try:
        date.fromisoformat(post_date)
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", post_date):
            raise ValueError
    except ValueError:
        errors["date"] = "The date must be a real date written as YYYY-MM-DD."
    else:
        if "id" not in errors and post_id[:10] != post_date:
            errors["date"] = "The date must be the same as the date in the id."
    post["date"] = post_date

    kind = data.get("kind")
    if kind not in KINDS:
        errors["kind"] = f"The kind must be one of: {', '.join(KINDS)}."
    post["kind"] = kind if isinstance(kind, str) else ""

    target = data.get("target")
    if not isinstance(target, str) or target not in allowed_targets:
        errors["target"] = ("The target must be one of the site's own pages, written as a path that ends "
                            "with / (for example /services/repair/).")
    post["target"] = target if isinstance(target, str) else ""

    for name in TEXT_FIELDS:
        value = data.get(name)
        if value is not None and not isinstance(value, str):
            errors[name] = "This must be text."
            value = ""
        text, too_long = clean_text(value, LIMITS[name], multiline=(name == "caption"))
        if name in REQUIRED and not text:
            errors[name] = "Please fill this in."
        elif too_long:
            errors[name] = f"Please keep this to {LIMITS[name]} characters or fewer."
        post[name] = text

    bullets = data.get("bullets") or []
    if not isinstance(bullets, list) or not all(isinstance(b, str) for b in bullets):
        errors["bullets"] = "Bullets must be a list of short lines of text."
        bullets = []
    cleaned = [clean_text(b, LIMITS["bullet"]) for b in bullets]
    if len(bullets) > MAX_BULLETS:
        errors["bullets"] = f"Please give at most {MAX_BULLETS} bullets."
    elif any(too_long for _, too_long in cleaned):
        errors["bullets"] = f"Please keep each bullet to {LIMITS['bullet']} characters or fewer."
    post["bullets"] = [text for text, _ in cleaned if text]

    ignored = sorted(str(key) for key in data if key not in KNOWN_FIELDS)
    return PostCheck(post, errors, duplicate, ignored)


def jpeg_size(data):
    """(width, height) of a JPEG, read from its frame header, or None if the data is not a
    well-formed JPEG. Reads only the headers, so no image library is needed."""
    if len(data) < 4 or data[:3] != b"\xff\xd8\xff":
        return None
    i = 2
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        if marker == 0xFF:            # fill byte before a marker
            i += 1
            continue
        if marker == 0x01 or 0xD0 <= marker <= 0xD8:   # markers without a length
            i += 2
            continue
        if marker in (0xD9, 0xDA):    # end of image / start of scan before any frame header
            return None
        (length,) = struct.unpack(">H", data[i + 2:i + 4])
        if length < 2:
            return None
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            if i + 9 > len(data) or length < 7:
                return None
            height, width = struct.unpack(">HH", data[i + 5:i + 9])
            return (width, height) if width and height else None
        i += 2 + length
    return None


# ---- Saving, reading, deleting -------------------------------------------------------------

def _row_to_post(row):
    post = dict(row)
    post["bullets"] = json.loads(post["bullets"] or "[]")
    return post


def picture_file(post_id, kind):
    """Where a post's picture is stored. kind is "card" or "square". The name always comes
    from the checked id, never from anything the sender chose."""
    if kind not in ("card", "square") or not valid_id(post_id):
        raise ValueError("bad picture request")
    return data_dir() / kind / f"{post_id}.jpg"


def _id_taken(conn, post_id):
    return (conn.execute("SELECT 1 FROM social_posts WHERE id = ?", (post_id,)).fetchone()
            or conn.execute("SELECT 1 FROM deleted_ids WHERE id = ?", (post_id,)).fetchone())


def create(post, card_bytes, square_bytes):
    """Save a checked post and its two pictures. Raises DuplicateId if the id was taken in
    the meantime (two requests at once). Either everything is saved or nothing is."""
    post_id = post["id"]
    finals = [picture_file(post_id, "card"), picture_file(post_id, "square")]
    temps = []
    with closing(connect()) as conn:
        try:
            # Pictures go to temporary names first, so a half-written file is never public.
            for data in (card_bytes, square_bytes):
                temp = data_dir() / f".tmp-{post_id}-{secrets.token_hex(4)}.jpg"
                temp.write_bytes(data)
                temps.append(temp)
            conn.execute("BEGIN IMMEDIATE")   # one writer at a time: the id check below is final
            if _id_taken(conn, post_id):
                raise DuplicateId(post_id)
            values = [json.dumps(post.get("bullets") or [], ensure_ascii=False) if c == "bullets"
                      else (post.get(c) or None) for c in COLUMNS]
            conn.execute(f"INSERT INTO social_posts ({', '.join(COLUMNS)}, created_at) "
                         f"VALUES ({', '.join('?' * len(COLUMNS))}, ?)", [*values, _now()])
            for temp, final in zip(temps, finals):
                os.replace(temp, final)
            conn.commit()
        except BaseException as error:
            conn.rollback()
            for path in temps:
                path.unlink(missing_ok=True)
            if not isinstance(error, DuplicateId):   # a duplicate's files belong to the first post
                for path in finals:
                    path.unlink(missing_ok=True)
            raise
    log.info("Social post created %s", post_id)
    return get(post_id)


def get(post_id):
    if not valid_id(post_id):
        return None
    with closing(connect()) as conn:
        row = conn.execute("SELECT * FROM social_posts WHERE id = ?", (post_id,)).fetchone()
    return _row_to_post(row) if row else None


def all_posts():
    """Every post saved on the server, newest first."""
    with closing(connect()) as conn:
        return [_row_to_post(row) for row in conn.execute("SELECT * FROM social_posts ORDER BY id DESC")]


def ids():
    with closing(connect()) as conn:
        return {row[0] for row in conn.execute("SELECT id FROM social_posts")}


def deleted():
    with closing(connect()) as conn:
        return {row[0] for row in conn.execute("SELECT id FROM deleted_ids")}


def delete(post_id):
    """Remove a server post and its pictures; its id can never be used again. Returns False
    if there was no such post."""
    if not valid_id(post_id):
        return False
    with closing(connect()) as conn:
        conn.execute("BEGIN IMMEDIATE")
        removed = conn.execute("DELETE FROM social_posts WHERE id = ?", (post_id,)).rowcount
        if removed:
            conn.execute("INSERT OR IGNORE INTO deleted_ids (id, deleted_at) VALUES (?, ?)", (post_id, _now()))
        conn.commit()
    if not removed:
        return False
    for kind in ("card", "square"):
        picture_file(post_id, kind).unlink(missing_ok=True)
    log.info("Social post deleted %s", post_id)
    return True


def picture_path(post_id, kind):
    """The stored picture of an existing post, or None (bad id, deleted post, missing file)."""
    if kind not in ("card", "square") or get(post_id) is None:
        return None
    path = picture_file(post_id, kind)
    return path if path.is_file() else None


# ---- Nightly backup ------------------------------------------------------------------------
# Run by ar-cooling-backup.timer (deploy/oracle/). The copy is on the same disk, so it guards
# against mistakes (a wrong delete), not against losing the server: see deploy/oracle/README.md.

DATED_FOLDER = re.compile(r"\d{4}-\d{2}-\d{2}")


def backup(root, keep=7, today=None):
    """Copy posts.db and both picture folders to <root>/<YYYY-MM-DD>/ and keep only the
    newest `keep` dated copies. Pictures never change once saved, so they are hard-linked
    (no extra disk space); a plain copy is used where a link is not possible.
    Returns the number of posts backed up, or None when there is nothing to back up yet."""
    source = data_dir()
    if not db_path().is_file():
        return None   # never create the live folder from here
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    day = (today or date.today()).isoformat()
    partial = root / f"{day}.partial"
    if partial.exists():
        shutil.rmtree(partial)
    partial.mkdir()

    # A consistent copy of the database even while the website is writing to it.
    with closing(sqlite3.connect(db_path(), timeout=30)) as live, \
            closing(sqlite3.connect(partial / "posts.db")) as copy:
        live.backup(copy)
        count = copy.execute("SELECT COUNT(*) FROM social_posts").fetchone()[0]

    for kind in ("card", "square"):
        (partial / kind).mkdir()
        folder = source / kind
        for picture in sorted(folder.glob("*.jpg")) if folder.is_dir() else []:
            try:
                os.link(picture, partial / kind / picture.name)
            except OSError:
                shutil.copy2(picture, partial / kind / picture.name)

    final = root / day
    if final.exists():   # a second run on the same day replaces that day's copy
        shutil.rmtree(final)
    partial.rename(final)

    dated = sorted(p for p in root.iterdir() if p.is_dir() and DATED_FOLDER.fullmatch(p.name))
    for old in dated[:-keep] if keep > 0 else []:
        shutil.rmtree(old)
    for stale in root.glob("*.partial"):   # left behind by an interrupted run
        shutil.rmtree(stale)
    return count


def _cli(argv):
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        from dotenv import load_dotenv
        load_dotenv(BASE_DIR / ".env")
    except ImportError:
        pass
    command = argv[1] if len(argv) > 1 else "list"
    if command == "list":
        for post in all_posts():
            print(f"{post['id']}  {post['kind']:<12} {post['target']:<40} {post['title']}")
        return 0
    if command == "backup" and len(argv) > 2:
        args = argv[3:]
        try:
            keep = int(args[args.index("--keep") + 1]) if "--keep" in args else 7
            # --date is for testing the clean-up of old copies without waiting for real days.
            today = date.fromisoformat(args[args.index("--date") + 1]) if "--date" in args else None
        except (IndexError, ValueError):   # option with no value, or not a number / date
            print("--keep needs a number and --date a date (YYYY-MM-DD).\n", file=sys.stderr)
            print(__doc__)
            return 2
        count = backup(argv[2], keep, today)
        if count is None:
            print(f"No social posts saved on this server yet ({db_path()}); nothing to back up.")
        else:
            print(f"Backed up {count} posts to {Path(argv[2]) / (today or date.today()).isoformat()}")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(_cli(sys.argv))
