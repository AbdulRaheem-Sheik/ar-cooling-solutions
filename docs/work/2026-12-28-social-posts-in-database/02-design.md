# Design: Social posts stored on the live server (no git commit per post)

## Approach

New posts are kept on the server in **their own small SQLite file plus a picture folder**,
`/var/lib/ar-cooling/social/`. This is separate from the content database, so
`store.py import --replace` and the 5-minute update cannot touch it. A new module,
`social_posts.py`, is built the same way as `enquiries.py`: it works out its own path from an
env var, creates its schema on first use, has a small command line, and logs ids only.

The posting task sends each post to a **token-protected API** on arcooling.in:
`POST /api/social/posts`, a multipart upload with the post's fields as JSON and two JPEG files.
The token comes from `AR_SOCIAL_API_TOKEN` in `/etc/ar-cooling.env`. It is compared in constant
time, and repeated failures from one address are blocked. Uploads are size-limited at two
points: in Waitress, before the body is read, and again in the route.

Pictures are checked with a JPEG header parser of about 30 lines written with the standard
library only (no Pillow). They are served by Flask at `/media/social/<id>.jpg` and
`/media/social/square/<id>.jpg` as `image/jpeg` with `nosniff` and a one-year cache.

`/go/<id>/` first looks in `data/social/posts.json` (git) and then in the server file. Git
posts are rendered exactly as today, so AC1's HTML stays identical byte for byte. The admin
gets a "Social posts" list and detail page, and can delete server posts (CSRF form). A nightly
systemd timer (the owner asked for it) copies the social data into
`/var/backups/ar-cooling/social/<date>/` and keeps 7 days. Pictures never change after they
are created, so the copies use hard links and take almost no extra disk space.

Why: no new packages and no new long-running process. Memory use stays small: at most 3 MiB
per upload request, and the body is spooled to a temp file by Waitress/Werkzeug, not held in
memory. This also matches patterns that already exist in the code: a separate SQLite file like
enquiries, `RateLimiter`, `secrets.compare_digest`, and admin pages like `/admin/enquiries`.

## Alternatives considered

- **Server posts as rows in `store.py`'s `records` table.** Rejected: `import --replace`
  runs `DELETE FROM records` and would wipe them (R17).
- **A JSON file instead of SQLite.** Rejected: concurrent creates and deletes need locking.
  SQLite gives that for free and is already used twice.
- **Base64 pictures inside a JSON body.** Rejected: 33% bigger, and the whole thing has to be
  held in memory. Multipart is spooled to disk by Werkzeug, and curl and urllib can both send
  it.
- **Pillow to check pictures.** Rejected (R18). Checking the size only needs the JPEG SOF
  header.
- **Serving pictures through Caddy (`file_server`).** Rejected: Caddy cannot read
  `/var/lib/ar-cooling` (mode 750, owner `arcooling`), and it would need a Caddyfile change.
  A few crawler fetches a day are trivial for Flask/Waitress, which streams files.
- **Server pictures under `/static/images/social/...`.** Rejected: `/static` is Flask's route
  into the code folder, which is reset on every update. A separate `/media/` prefix keeps
  the two sources apart.
- **Backup copied as plain files.** Rejected as the default: 7 full copies at about 1 GB a year
  would grow to several GB. Hard links cost nothing because pictures are immutable. Plain
  copy is kept as the fallback when a link is not possible.

## Changes by file

### `social_posts.py` (new, about 200 lines, modelled on `enquiries.py`)
- **Paths.** `data_dir()` returns `AR_SOCIAL_DIR` if set, else `<folder of AR_DATABASE_PATH>/social`
  (`/var/lib/ar-cooling/social` on the server, which is already in the service's
  `ReadWritePaths`), else `instance/social` (git-ignored). Inside it:
  `posts.db`, `card/<id>.jpg`, `square/<id>.jpg`. Nothing is created at import time, only on
  first use, so `build_static.py` never makes folders.
- **Schema** (`CREATE TABLE IF NOT EXISTS`, WAL like the others):
  ```sql
  social_posts(id TEXT PRIMARY KEY, date TEXT NOT NULL, kind TEXT NOT NULL, target TEXT NOT NULL,
               title TEXT NOT NULL, description TEXT NOT NULL, tag TEXT, headline TEXT,
               bullets TEXT /* JSON list */, caption TEXT, hashtags TEXT, created_at TEXT NOT NULL)
  deleted_ids(id TEXT PRIMARY KEY, deleted_at TEXT NOT NULL)   -- an id is never reused (see Questions)
  ```
- **Constants:** `ID_PATTERN = r"(\d{4}-\d{2}-\d{2})-([1-9])"`, `KINDS = ("service", "sales", "spare parts")`,
  `LIMITS` (title 90, description 200, tag 30, headline 90, bullet 80 × 3, caption 2200,
  hashtags 300), `CARD_SIZE = (1200, 630)`, `SQUARE_SIZE = (1080, 1080)`,
  `MAX_PICTURE_BYTES = 1 MiB`, `MAX_REQUEST_BYTES = 3 MiB`.
- `check_post(data, allowed_targets, taken_ids) -> (post, errors)`. This is a pure function, like
  `check_enquiry`. `errors` maps each field to a plain-English message. Text goes through
  `clean_text` (move it from `app.py` to this module, or import it): control characters are
  stripped, and only the caption may contain newlines. `id` must match the pattern and be a
  real date (`date.fromisoformat`), and it must not be in `taken_ids` (git ids, server ids
  and deleted ids; a clash gives a separate "duplicate" flag so the route answers 409). `date`
  must equal the id's date. `kind` must be in `KINDS`. `target` must be a `str` that is in
  `allowed_targets` (exact match). Every rule in AC5 follows from that exact match: absolute
  URLs, `//`, `\`, `javascript:`, `?x=1`, a missing slash and unknown pages are all simply not
  in the set. `bullets` must be a list of at most 3 strings. Unknown keys are ignored and
  their names returned in `"ignored"`. They are never stored. Drawing-only fields such as
  `photo` and `photo_position` land here.
- `jpeg_size(data) -> (width, height) | None`. Checks that the data starts with `FF D8 FF`, then
  walks the markers to the first SOF0–SOF15 (excluding C4, C8 and CC) and reads height and
  width. It returns None on anything malformed, and it is bounded by `len(data)`. A PNG or a
  text file returns None.
- `create(post, card_bytes, square_bytes)`. Each picture is written to
  `<folder>/.tmp-<id>-<token_hex(4)>.jpg`. Then `BEGIN IMMEDIATE`, then the id is checked again
  against `social_posts` and `deleted_ids` (this catches races, raises `DuplicateId`), then
  `INSERT`, then `os.replace` moves the temp files to `card/<id>.jpg` and `square/<id>.jpg`,
  then `COMMIT`. If anything fails, it rolls back and unlinks the temp and final files. File
  names come only from the validated id, never from the uploaded file name. Logs
  `"Social post created <id>"`.
- `all_posts()` (newest first, `ORDER BY id DESC`), `get(id)`, `ids()`, `deleted()`.
- `delete(id)`: in one transaction, deletes the row and inserts into `deleted_ids`; then unlinks
  both pictures (`missing_ok`). Logs `"Social post deleted <id>"`.
- `picture_path(id, kind)`: returns a path only if the id matches the pattern and the row exists.
- **CLI:** `python social_posts.py list` and
  `python social_posts.py backup <root> [--keep 7]`. The backup:
  - makes `<root>/<YYYY-MM-DD>/`;
  - copies `posts.db` with `sqlite3.Connection.backup()` (a consistent copy even while the app
    writes);
  - recreates `card/` and `square/` there with `os.link`, falling back to `shutil.copy2` on
    `OSError`;
  - writes to `<date>.partial` first and renames it when finished;
  - deletes all but the newest `--keep` dated folders;
  - prints one line ("Backed up N posts to …").

### `app.py`
- `import social_posts`.
- `RateLimiter`: add `blocked(key)`, which says "already at the limit" without recording a hit,
  so a failed-token counter can be checked before the token is compared.
  `social_auth_failures = RateLimiter(limit=10, window=900)`.
- `social_api_token()` reads `AR_SOCIAL_API_TOKEN` on each call, so tests can toggle it.
  `""` if shorter than 32 characters.
- `social_api_auth()` returns `None` (ok) or an error response, in this order:
  1. Token not set → 403 `{"ok": false, "message": "Posting from outside is switched off on this server."}`.
  2. Address `blocked` → 429.
  3. Read only the `Authorization: Bearer <token>` header (never the query string). Compare with
     `hmac.compare_digest(sha256(sent), sha256(expected))`, so neither the content nor the
     length leaks through timing.
  4. Wrong or missing → `social_auth_failures.allow(addr)` (records the failure), then 401 with
     `WWW-Authenticate: Bearer`. The message never echoes the header.
- Routes (all `@csrf.exempt`: no cookies are used, the token is the authorisation; JSON answers
  get `X-Content-Type-Options: nosniff` and `Cache-Control: no-store`):
  - `POST /api/social/posts`:
    1. auth;
    2. `request.content_length` missing → 411, or over `MAX_REQUEST_BYTES` → 413, before
       touching `request.form` or `request.files`;
    3. `json.loads(request.form["post"])` must be a dict, else 400;
    4. `check_post` with `allowed_targets = set(sitemap_paths())` and
       `taken = git ids ∪ server ids ∪ deleted ids`;
    5. for `card` and `square`, `file.stream.read(MAX_PICTURE_BYTES + 1)`: too big → 400
       "picture is over 1 MB"; `jpeg_size` must equal the expected size, else 400 "the share
       card must be a 1200x630 JPEG";
    6. `social_posts.create`.

    Answers: 201 `{ok, id, share_url, card_url, square_url, ignored}`, 409 for a duplicate
    id, 400 `{ok: false, message, errors}`.
  - `GET /api/social/posts`: auth, then `{ok, posts: [{id, date, kind, target, title, source: "git"|"server", share_url}]}`
    (git and server merged, newest first).
  - `DELETE /api/social/posts/<post_id>`: auth. A git id gives 403 "This post is in git and can
    only be removed by a git change." An unknown id gives 404. Otherwise delete and answer 200.
- `get_all_social_posts()` merges the git list (each gets `source: "git"`) with
  `social_posts.all_posts()` (`source: "server"`), sorted by id descending. `get_social_posts()`
  stays git-only and unchanged, because `build_static.py` and `check_live` rely on it.
- `share_page(post_id)`: the git lookup stays as it is now. If the id is not in git, it checks
  `ID_PATTERN` and then `social_posts.get(id)`. A server post whose card file is missing → 404.
- `render_share_page(post)`: the only change is
  `image_url = SITE_URL + (post.get("image_path") or f"/static/images/social/{post['image']}")`.
  Git posts have no `image_path`, so their HTML is byte-identical (AC1). Server posts get
  `image_path = "/media/social/<id>.jpg"`. Everything else (noindex, canonical, redirect,
  escaping) is shared. The target escaping stays, even though the target is now validated.
- `GET /media/social/<id>.jpg` and `GET /media/social/square/<id>.jpg`: id validated, the row
  must exist (so a deleted post gives 404 even if a file were left behind), then
  `send_file(path, mimetype="image/jpeg", max_age=31536000)`. Add
  `X-Content-Type-Options: nosniff` and `Cache-Control: public, max-age=31536000, immutable`.
- Admin (all `@admin_required`):
  - `GET /admin/social` (strict_slashes=False) renders `admin_social.html` with the merged list.
  - `GET /admin/social/<post_id>` renders `admin_social_post.html`.
  - `POST /admin/social/<post_id>/delete` (CSRF by `CSRFProtect`): git post → message
    "read-only"; requires the form field `confirm=yes` (from the required checkbox), else
    returns with a message; deletes, then redirects to the list with a flash message held in
    `session["social_admin_message"]`, like enquiries.
- `admin_dashboard`: passes `social_count` (git + server totals) for a new panel.
- `handle_csrf_error`: no change needed. It already answers 400 for other endpoints.

### `serve.py`
- Passes `max_request_body_size=social_posts.MAX_REQUEST_BYTES` (3 MiB) to `serve(...)`.
  Waitress then refuses an oversized `Content-Length` with 413 before reading the body, and it
  stops chunked bodies at the limit (AC6, "without reading it all"). Every other request on the
  site is far smaller: the largest admin JSON edit is a few tens of KB.

### Templates (new; the same inline-style approach as `admin_enquiries.html`, `noindex, nofollow`, no Google tag)
- `admin_social.html`: breadcrumb "ADMIN PANEL / SOCIAL POSTS"; one row per post, newest
  first, showing date, id, kind, title, target, a "Git" or "Server" tag, and a share-card
  thumbnail at `width=160` with `loading="lazy"`. Each row links to the detail page.
- `admin_social_post.html`: both pictures. The square picture has an "Open / save for
  Instagram" link (`download`). Also shows the title and description, and the caption plus
  hashtags in a `<textarea readonly>` that is easy to select and copy on a phone. Shows the
  `/go/<id>/` link and the target link. For server posts only, a delete form with the CSRF
  token, a required checkbox "I understand that links already shared for this post will stop
  working", and `onsubmit="return confirm(...)"` as a second prompt when JS is on. Git posts
  show the note "Stored in git: view only".
- `admin_dashboard.html`: a "Social posts" panel next to "Enquiries" (count, "Open social
  posts" button).

### `tools/make_social_posts.py`
- Moves the drawing loop into `draw(posts, out_dir)`. The scratch HTML goes into `out_dir`, not
  `static/images/social/`. With no arguments it behaves exactly as today.
- New: `--post FILE --out DIR [--send]`. It reads one post JSON, draws
  `DIR/<id>-card.jpg` and `DIR/<id>-square.jpg`, and with `--send` calls the API. It never
  writes into the repo (AC14).
- New: `--list` and `--delete ID` as thin wrappers.

### `tools/social_api.py` (new, standard library only)
- `send(post, card_path, square_path)`, `list_posts()`, `delete(id)`. It builds the multipart
  body by hand (about 20 lines) and uses `urllib.request`.
- The server address comes from `AR_SOCIAL_API_URL` (default `https://arcooling.in`) and the
  token from the env var `AR_SOCIAL_API_TOKEN`. It exits with a clear message if the token is
  missing.
- It prints the server's JSON answer but never the token.

### `tools/check_site.py`: see Test plan. `FORBIDDEN_IN_SITEMAP` gains `"/media/"` and `"/api/"`.

### `deploy/oracle/`
- `ar-cooling-backup.service` (new): `Type=oneshot`, runs as root,
  `EnvironmentFile=/etc/ar-cooling.env`, `Nice=10`, `IOSchedulingClass=idle`, and
  `ExecStart=/opt/ar-cooling/.venv/bin/python /opt/ar-cooling/social_posts.py backup /var/backups/ar-cooling/social --keep 7`.
  There is deliberately no `ProtectSystem=strict`: its read-only bind mounts would put the
  source and the backup on different mounts, and `os.link` would fail with EXDEV. This is the
  same trust level as `ar-cooling-update.service`.
- `ar-cooling-backup.timer` (new): `OnCalendar=*-*-* 02:30:00 Asia/Kolkata`,
  `RandomizedDelaySec=10min`, `Persistent=true` (runs after a reboot if a night was missed).
- `setup.sh`:
  - adds `install -d -m 700 /var/backups/ar-cooling` and installs and enables the new
    unit and timer, next to the update timer;
  - the env-file template gains a commented block with an empty `AR_SOCIAL_API_TOKEN=`
    ("off until set; 32+ characters") and the optional `AR_SOCIAL_DIR`;
  - the header comment lists the new folder and timer.
- `update.sh`: the comment changes from "social posts" to "pictures of posts in git". No code
  change.
- `README.md` (deploy): a new "Social posts" section covering the token (generate, set,
  restart, how to replace it), where posts are kept, the nightly backup (where, how to check,
  how to restore), the manual off-server copy, and that `posts.json` no longer takes new
  posts. The "Back up the database" row says to copy the whole `/var/lib/ar-cooling/`
  (enquiries inside it: keep it private).

### `README.md` (root)
- Replace the "Social media posts" row: new posts are drawn and sent with
  `tools/make_social_posts.py --post … --send`. `posts.json` holds only the older posts.

### Not changed
`store.py`, `enquiries.py`, `Caddyfile`, `ar-cooling.service` (its `ReadWritePaths` already
covers the new folder), `requirements.txt`, `build_static.py`, `data/social/*.json`.

## Data & migration
- **No change to `data/*.json` and no live content-DB step.** Git posts stay exactly where
  they are (owner decision 4).
- The server file and folders are created on the first API call or the first admin page view
  that lists posts. Nothing needs migrating.
- `store.py import --replace` only touches `ar_cooling.db` → `records`. The update script only
  touches `/opt/ar-cooling`. Neither can reach `/var/lib/ar-cooling/social/` (R17).
- `plan.json` stays in git unchanged. The task plans from `GET /api/social/posts` (owner
  decision 4).

## URLs & SEO
- **Unchanged:** every `/go/<git-id>/` page, byte-identical, and every
  `/static/images/social/...` picture.
- **New public:** `/go/<server-id>/` (same template: `noindex, follow`, canonical = target,
  redirect), `/media/social/<id>.jpg`, `/media/social/square/<id>.jpg`. None of these go in
  the sitemap, because `public_page_paths()` is not touched. `robots.txt` is unchanged; the
  pictures must stay crawlable so X, Facebook and LinkedIn can fetch them.
- **New private:** `/api/social/posts` (GET, POST), `/api/social/posts/<id>` (DELETE), and
  `/admin/social`, `/admin/social/<id>`, `/admin/social/<id>/delete`. `/admin` is already
  disallowed in robots. The API answers 401/403 to everyone without the token.
- **Open-redirect protection:** a target is accepted only if it is exactly one of the
  `sitemap_paths()` at creation time. If a page is later renamed in admin, the stored target
  just 404s on our own site. It can never point off-site.

## Deployment notes
These steps are for the owner. Merging only switches the code on; the API stays **off** until
step 1.
1. Generate a token on the server: `python3 -c "import secrets; print(secrets.token_urlsafe(32))"`
   (43 characters). Then `sudo nano /etc/ar-cooling.env` and add `AR_SOCIAL_API_TOKEN=<token>`.
2. After the merge has gone live, run `sudo bash /opt/ar-cooling/deploy/oracle/setup.sh arcooling.in main`.
   This installs the backup timer and creates `/var/backups/ar-cooling`, and it restarts the
   app so the token is picked up. (`sudo systemctl restart ar-cooling` alone also enables
   the API, but without the backup.)
3. Check that the backup works: `sudo systemctl start ar-cooling-backup`, then
   `sudo journalctl -u ar-cooling-backup -n 5` and `systemctl list-timers ar-cooling-backup.timer`.
4. In claude.ai Settings > Capabilities, add `arcooling.in` to the posting task's allowed
   domains. Put the token in the task's secret or environment settings as
   `AR_SOCIAL_API_TOKEN`, not in its written instructions.
5. Update the posting task's instructions:
   - draw and send with `python tools/make_social_posts.py --post post.json --out /tmp/social --send`;
   - check ids and topics with `--list`;
   - do not edit `posts.json` or `plan.json`;
   - post the `share_url` that comes back.
- No new Python packages. Memory: no new resident process. The backup oneshot runs for
  seconds at night.

### How the posting task calls the API (request format)
```
POST https://arcooling.in/api/social/posts
Authorization: Bearer <AR_SOCIAL_API_TOKEN>
Content-Type: multipart/form-data
  post   = {"id":"2026-12-29-1","date":"2026-12-29","kind":"service","target":"/services/repair/",
            "title":"…","description":"…","tag":"AC Service","headline":"Lead |accent",
            "bullets":["…","…","…"],"caption":"…","hashtags":"#arcooling …"}
  card   = <file, JPEG 1200x630, ≤1 MB>
  square = <file, JPEG 1080x1080, ≤1 MB>
→ 201 {"ok":true,"id":"2026-12-29-1","share_url":"https://arcooling.in/go/2026-12-29-1/",
        "card_url":"https://arcooling.in/media/social/2026-12-29-1.jpg",
        "square_url":"https://arcooling.in/media/social/square/2026-12-29-1.jpg","ignored":["photo"]}
→ 409 id already used · 400 {"ok":false,"message":"…","errors":{"target":"…"}} · 401/403/411/413/429
GET    https://arcooling.in/api/social/posts            → {"ok":true,"posts":[{id,date,kind,target,title,source,share_url}]}
DELETE https://arcooling.in/api/social/posts/<id>       → 200 / 403 (git post) / 404
```
A retry after a dropped connection gets 409 if the first attempt was saved. The task treats a
409 for an id it just sent as "already saved" and confirms with GET.

## Test plan
`check_site.py` gains `check_social(site)`. `load_app()` sets `AR_SOCIAL_DIR` to the temp
folder and `AR_SOCIAL_API_TOKEN` to a random 43-character value. The test pictures are the real
first git post's card and square from `static/images/social/` (true JPEGs of the right sizes)
and any `.png` in `static/images/`. Log lines are captured as in `check_enquiries`.

| AC | How it is checked |
|---|---|
| AC1 | `check_site`: each git post's `/go/` page has og:image and twitter:image = `SITE_URL/static/images/social/<image>`, canonical = `SITE_URL+target`, and the redirect = target. The tester saves the `/go/` HTML for every git id on `main` before the change, diffs it after (it must be identical), and runs `check_site.py --live` after release. |
| AC2 | `check_site`: a valid create returns 201. `/go/<id>/` returns 200, and its og:image path (SITE_URL stripped) fetched with the test client gives 200, `image/jpeg`, `nosniff`, and bytes equal to the upload. The square URL gives 200. |
| AC3 | `check_site`: the share page contains `location.replace("<target>")` and `href="<target>"`, and the target returns 200. The tester checks in a real browser on a phone. |
| AC4 | `check_site`: no header, a wrong token, and the token's first 42 characters each give 401 and leave the post count unchanged. With `AR_SOCIAL_API_TOKEN` unset and then set to 31 characters, POST, GET and DELETE give 403 and `/` gives 200. After 10 failures, the 11th request (even with the right token) gives 429, and the limiter is then cleared. |
| AC5 | `check_site`: a table of each bad field from AC5 → 400 (409 for the server-id repeat) with the field in `errors`, and nothing saved. A title containing `<script>` is saved; the share page, admin list and detail page contain `&lt;script&gt;` and never `<script>alert`. |
| AC6 | `check_site`: PNG renamed, text file, swapped card/square, card padded past 1 MiB → 400. A body declaring more than 3 MiB → 413 at the route. With filename `../../app.py`, the stored file is `card/<id>.jpg` and nothing else in the temp folder changes (compare file lists before and after). The tester also runs `serve.py` locally and sends a 4 MB `curl` upload: 413 from Waitress immediately. |
| AC7 | `check_site`: create, then run `store.py import --replace` against the throwaway content DB (subprocess with the same env); the post and its pictures are still served. Re-importing `app` is not needed, because the files are read per request. The tester restarts `serve.py` locally and, after release, checks a post across one real update. |
| AC8 | `check_site`: GET returns git ids and the new server id with the right `source`. Without the token → 401. |
| AC9 | `check_site`: `/admin/social` logged out → 302 to login. Logged in: rows in newest-first order and "Server"/"Git" tags. The detail page has both picture URLs, the caption and the hashtags. A git post has no delete form. Delete without CSRF → 400. Delete without `confirm` → not deleted. Delete with both → `/go/` and both picture URLs 404. No Google tag on either page. |
| AC10 | `check_site`: DELETE on a server id → 200 and `/go/` → 404. DELETE on `2026-11-13-1` → 403, and the git post still works. Re-creating a deleted id → 409. |
| AC11 | `check_site`: the captured log has "Social post created/deleted <id>" and does not contain the token, nor any of the first 32 bytes of the picture data. |
| AC12 | The existing build step in `check_site`: the build passes, `_site/go/` holds exactly the git ids, and the sitemap has no `/go/`, `/media/` or `/api/`. |
| AC13 | Review: `requirements.txt` is unchanged, and the only new unit is the backup oneshot and timer (see Questions 1). |
| AC14 | The tester, in a fresh clone: `make_social_posts.py --post example.json --out /tmp/x --send` with `AR_SOCIAL_API_URL=http://127.0.0.1:8080` against a local `serve.py`, then `git status` is clean and the AC2 checks pass. |
| AC15 | Manual after release: paste the link into the X, Facebook and LinkedIn post boxes (and the Facebook Sharing Debugger). |
| Backup | Tester: run `python social_posts.py backup <tmp> --keep 2` three times on three fake dates (or with the folder's date injected). Only 2 folders remain, `posts.db` opens with the same rows, and the pictures match. On Linux, the inode is shared when on the same filesystem. |

## Risks & mitigations
- **Byte-identical git share pages (R1).** `render_share_page` changes by one expression with
  the same result for git posts. The AC1 HTML diff and `check_site --live` catch any drift.
- **Token leak.** It is header only, never in a query string (Caddy has no access log
  configured; if one is added, Caddy redacts `Authorization` by default). It is never logged
  or echoed. To replace it: one line in the env file plus a restart.
- **Brute force.** 43 random characters plus 10 failures per 15 minutes per address. The block
  is checked before the comparison, so a blocked address cannot test tokens.
- **Disk growth** (about 0.5–1 GB a year). Backups are hard links, so they add almost no space.
  The README gives `du -sh /var/lib/ar-cooling` as a check. The detail page notes that the
  pictures are about 300 KB each.
- **The backup is on the same disk.** It protects against mistakes and bugs (a wrong delete),
  not against losing the server. The README keeps the manual off-server `scp` of
  `/var/lib/ar-cooling/` and says this plainly.
- **Picture uploads using memory.** Waitress limits the body to 3 MiB before reading it, and
  Werkzeug spools files over 500 KB to `/tmp` (PrivateTmp). The route reads at most
  1 MiB + 1 byte per file. Worst case is about 8 threads × 3 MiB.
- **A target page renamed later.** The share page then sends visitors to a 404 on our own site.
  This is acceptable and the same as git posts today. The admin detail page shows the target
  so it can be spotted.
- **A git post later added with an id that a server post already uses.** Git wins in
  `share_page`. Since `posts.json` no longer takes new posts this is unlikely; the admin list
  marks an id that appears twice.
- **The posting task's network list does not include arcooling.in.** The send fails with a
  clear connection error. Owner step 4.

## Questions for requirements
1. **Backup timer vs R18 and AC13.** R18 says "no background workers or scheduled jobs on the
   server" and AC13 says "the server runs no new service or timer", but owner decision 2 asks
   for a nightly backup by systemd timer or cron. *Recommendation:* the owner decision is
   final. Read AC13 as "no new service or timer other than the nightly backup oneshot and
   timer". The tester should check that exactly that one is added.
2. **Reusing a deleted id.** The requirements do not say. *Recommendation:* refuse it (409),
   because X, Facebook and LinkedIn cache the old card for that address. This also fits "delete
   and create again with a new id" in Out of scope. It costs one small `deleted_ids` table.
3. **The "3 MB request" limit applies to the whole site at the Waitress level.** Meeting AC6's
   "refused without reading it all" needs the server-wide body limit, because Waitress
   buffers the whole body before Flask sees it. *Recommendation:* accept it. No other form on
   the site comes close. Units are MiB (1 MiB per picture, 3 MiB per request).
4. **What the backup covers.** Owner decision 2 says "social posts data and pictures".
   *Recommendation:* back up only `social/` nightly. The content DB and enquiries keep their
   documented manual backup. Adding them later would be a one-line change, but enquiries hold
   customer data and should not be copied around without the owner choosing to.
