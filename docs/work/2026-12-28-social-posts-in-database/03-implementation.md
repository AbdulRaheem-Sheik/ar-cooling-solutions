# Implementation: Social posts stored on the live server (no git commit per post)

## Summary
New social posts are sent by the posting task to a token-protected API
(`POST /api/social/posts`, multipart: `post` JSON + `card` + `square` JPEGs). They are stored
outside the code folder in their own SQLite file and picture folder (`social_posts.py`,
default `/var/lib/ar-cooling/social/`). They work at `/go/<id>/` straight away, and their
pictures are served at `/media/social/<id>.jpg` and `/media/social/square/<id>.jpg`. Git posts
are unchanged: their share pages are byte-identical. The admin gets a "Social posts" list and
detail page with CSRF-protected delete for server posts. The task gets list and delete through
the token. `tools/make_social_posts.py --post … --out … --send` draws and sends a post
without touching the repo. A nightly systemd timer copies the social data, using hard links
and keeping 7 days. Waitress caps request bodies at 3 MiB.

## Files changed
- `social_posts.py` (new): paths (`AR_SOCIAL_DIR` / next to `AR_DATABASE_PATH` / `instance/social`), schema (`social_posts`, `deleted_ids`), `check_post` (pure; returns `PostCheck(post, errors, duplicate, ignored)`), `jpeg_size` (stdlib header parser), `create` (temp files → `BEGIN IMMEDIATE` → re-check id → insert → `os.replace` → commit; full cleanup on failure), `get/all_posts/ids/deleted/delete/picture_path`, `backup()` and the CLI (`list`, `backup <root> [--keep N] [--date YYYY-MM-DD]`). `clean_text` moved here.
- `app.py`: imports `social_posts`, `hmac`, `send_file`. `clean_text = social_posts.clean_text`. `RateLimiter.blocked()`. Social section: `server_post_paths`, `get_all_social_posts` (git+server merged, newest first, `shadowed` flag), a one-expression change in `render_share_page` (`image_path`), `share_page` falls back to server posts, `/media/social/...` routes (image/jpeg, nosniff, `public, max-age=31536000, immutable`). API: `social_api_token`, `social_api_auth` (off → 403, blocked → 429, Bearer header only, sha256 + `hmac.compare_digest`, failure → 401 + `WWW-Authenticate`), `social_api_answer` (nosniff, no-store), `POST/GET /api/social/posts`, `DELETE /api/social/posts/<id>`. Admin: `/admin/social`, `/admin/social/<id>`, `POST /admin/social/<id>/delete`. The dashboard gets `social_count`.
- `serve.py`: `max_request_body_size=social_posts.MAX_REQUEST_BYTES`.
- `templates/admin_social.html`, `templates/admin_social_post.html` (new); `templates/admin_dashboard.html` (Social posts panel).
- `tools/social_api.py` (new, stdlib): `send`, `list_posts`, `delete`, hand-built multipart, `AR_SOCIAL_API_URL` / `AR_SOCIAL_API_TOKEN`; never prints the token.
- `tools/make_social_posts.py`: drawing moved into `draw(jobs)`; with no arguments it behaves as before (git posts). Adds `--post FILE --out DIR [--send]`, `--list`, `--delete ID`.
- `tools/check_site.py`: `check_social()` (42 checks), `/media/` and `/api/` added to `FORBIDDEN_IN_SITEMAP`, a test token and folder in `load_app`, and a static-build check that `_site/go/` holds exactly the git ids.
- `deploy/oracle/ar-cooling-backup.service`, `deploy/oracle/ar-cooling-backup.timer` (new).
- `deploy/oracle/setup.sh`: `/var/backups/ar-cooling` (arcooling, 700), installs and enables the backup timer, adds a token block to the env template, updates the header comment.
- `deploy/oracle/update.sh`: comment only.
- `deploy/oracle/README.md`: new "Social posts" section (token, task use, admin, storage, backup, restore, off-server copy); the backup row now covers all of `/var/lib/ar-cooling/`.
- `README.md`: "Social media posts" row rewritten.
- `.env.example`: `AR_SOCIAL_API_TOKEN`, `AR_SOCIAL_DIR`.

## Requirements covered
- R1: git lookup in `share_page` is unchanged. `render_share_page` gives byte-identical HTML for git posts (diffed for all 9 ids before and after: identical).
- R2: `get_all_social_posts()` is used by the admin list and `GET /api/social/posts`. `social_taken_ids()` = git ∪ server ∪ deleted.
- R3: `POST /api/social/posts` → `/go/<id>/` works on the next request, with no restart.
- R4: `social_api_token()` reads the env on each request; unset or under 32 characters → 403 for POST/GET/DELETE.
- R5: constant-time compare of the sha256 digests; Bearer header only (a query string is ignored); 10 failures per 15 min per address, then 429 (checked before comparing).
- R6: the token is never logged or echoed. Log lines are only `Social post created/deleted <id>`.
- R7: `check_post` checks id pattern and real date, duplicates (409), date = id date, kind, target in exact `sitemap_paths()`, lengths, and bullets; unknown keys are ignored and reported in `ignored`. Jinja and `html.escape` show text as plain text.
- R8: `jpeg_size` checks the content; exact sizes; each picture read up to 1 MiB + 1 byte; `Content-Length` > 3 MiB → 413 before parsing; Waitress limit; stored names come only from the id.
- R9: `/var/lib/ar-cooling/social/` (already in the service's `ReadWritePaths`).
- R10: `/media/social/<id>.jpg` and `/media/social/square/<id>.jpg`: `image/jpeg`, nosniff, cached for a year, immutable; og/twitter:image point at the card.
- R11: `GET /api/social/posts` (id, date, kind, target, title, source, share_url) plus `deleted_ids`.
- R12: `make_social_posts.py --post/--out/--send`; the server address comes from `AR_SOCIAL_API_URL` and the token from env; it refuses an `--out` inside the repo.
- R13/R14: admin list and detail pages (both pictures, a download link for the square, caption and hashtags in a readonly textarea, the `/go/` link, the target).
- R15: delete form with CSRF, a required checkbox and a JS `confirm()`; the route also requires `confirm=yes`; git posts are read-only.
- R16: `DELETE /api/social/posts/<id>`: git → 403, unknown → 404.
- R17: separate file and folder; checked by running `store.py import --replace` in check_site.
- R18: no new packages; the only new unit is the backup oneshot and timer (an owner decision).
- R19: the share template is unchanged; `/go/`, `/media/` and `/api/` are not in the sitemap.
- R20: `build_static.py` is unchanged and passes; `_site/go/` holds the 9 git ids only.
- R21: `check_social()` in `tools/check_site.py`.
- R22: `deploy/oracle/README.md` and `README.md`.

## Deviations from design
1. **The backup service runs as `User=arcooling`, not root.** If root opened the live WAL database, it could leave root-owned `posts.db-wal` / `posts.db-shm` files. The website would then fail to save posts. Running as the website's user avoids that. `setup.sh` creates `/var/backups/ar-cooling` owned by arcooling, mode 700. Hard links still work, because the user owns the files and there is still no `ProtectSystem`. `NoNewPrivileges=true` was added.
2. **`backup` never creates the live folder.** If `posts.db` does not exist yet, it prints "nothing to back up" and exits 0.
3. **`check_post` returns a `PostCheck` named tuple** `(post, errors, duplicate, ignored)` instead of `(post, errors)`. The design asked for both a duplicate flag and the ignored names, and this carries them.
4. **`GET /api/social/posts` also returns `deleted_ids`.** Deleted ids can never be reused, so the task needs them to choose a free id.
5. **The drawing scratch HTML goes to a temporary folder**, not into `out_dir`. Same effect: nothing is left in the repo or the out folder.
6. **`--post` skips drawing when both pictures already exist in `--out`.** This follows the tool's existing "draw only what is missing" behaviour, and it lets a retry re-send without re-drawing.
7. **`--date` option on `social_posts.py backup`**, for testing the 7-day clean-up (the design's test plan mentions an injected date).
8. **Restore instructions use `cp -a --update=none`** for the pictures. A plain `cp -a` from the backup fails with "are the same file", because the backup pictures are hard links to the live ones.
9. `.env.example` gained the two new settings (not listed in the design).

## Checks run
- `python tools/check_site.py` (Linux, a venv in /tmp with `requirements.txt`): **ALL CHECKS PASSED**, 129 PASS, 42 of them new social checks covering AC2–AC11 and the backup.
- `python tools/build_static.py`: passes (176 pages + 404). `_site/go/` = the 9 git ids; the sitemap has no `/go/`, `/media/` or `/api/`; no `instance/` folder is created.
- AC1: `/go/<id>/` HTML for all 9 git posts dumped before and after the change: `diff -r` identical.
- Local `serve.py` (Waitress): a 4.5 MB upload → 413 in 7 ms; the same upload chunked → 413; `/` → 200.
- End to end: `make_social_posts.py --post … --out /tmp/… --send` against local `serve.py` → 201 (non-ASCII title fine). Re-send → 409. `--list` shows it as server. `/go/` → 200. Card headers: `image/jpeg`, nosniff, immutable. `--delete` → 200. With no token: a clear message. `--out` inside the repo: refused. Server log has only the created/deleted ids; the token appears 0 times.
- `jpeg_size` fuzz (3,000 truncated or corrupted inputs): no exceptions.
- `bash -n` on `setup.sh` and `update.sh`: OK.
- Not run here: Playwright drawing (no Chrome or Playwright in this workspace), `systemd-analyze verify` on the new units, `check_site.py --live` (the live site cannot be reached from here).

## Commits
- `181ae16` Store new social posts on the server, sent by the posting task over a token API
- (follow-up) Record the commit hash in 03-implementation.md

## Rework log
(none yet)
