# Test report: Social posts stored on the live server (no git commit per post) — PASS

## Environment
- Branch `feature/social-posts-in-database`, commit `8e3c740` (working tree clean before and
  after testing; no code was changed).
- Linux, Python 3.13, a throwaway venv in `/tmp` built from `requirements.txt` (the Windows
  `.venv` does not exist here). Playwright 1.x installed in that venv. Its own Chromium could
  not be downloaded (`cdn.playwright.dev` is blocked by this session's network settings), but
  the tool uses the system `google-chrome` (Chrome for Testing 158), which was already installed.
- How I tested:
  - My own Flask test-client script (`/tmp/ttest/acc.py`, 150 checks). It used throwaway
    content, enquiries and social folders, a random 43-character token and a test-only admin
    login.
  - A real Waitress server (`serve.py`) on port 18080, started from a **fresh clone** of the
    branch with throwaway data folders, tested with `curl`.
  - Playwright with the system Chrome, at phone (390 px) and desktop (1366 px) widths.
  - A simulated update: a bare repo standing in for GitHub, then a modified `update.sh` with
    `APP_DIR` pointed at a temp clone and `systemctl`/`pip` replaced by `echo`.
- No real customer data, no real admin password, and no requests to the live server.

## Regression
- `tools/check_site.py`: **ALL CHECKS PASSED**. This includes the 42 new "Social posts API and
  admin" checks and the static build (176 pages + 404, link and sitemap check OK).
  `static build has share pages for the 9 git posts only` passed.
- `tools/build_static.py`: passes ("Built 176 pages + 404 ... All internal links and sitemap
  OK"). `_site/go/` holds exactly the 9 git ids, `_site/sitemap.xml` has 0 `/go/`, `/media/`
  or `/api/` entries, and no `instance/` folder was created. `git status` was clean after both
  runs.

## Acceptance criteria

| AC | Result | Evidence |
|---|---|---|
| AC1 (local) | PASS | `/tmp/ttest/dump_go.py` saved `/go/<id>/` for all 9 git ids from `main` (git archive) and from the branch. All 9 gave 200, and `diff -r` showed them **byte-identical**. Unknown ids gave 404, and a missing trailing slash gave 308. |
| AC1 (live) | NOT RUN, post-merge | arcooling.in cannot be reached from here. Run `check_site.py --live` after release. |
| AC2 | PASS | Test client: create → 201 `{ok, id, share_url, card_url, square_url, ignored:["photo"]}`. `/go/<id>/` → 200, and og:image = twitter:image = `https://arcooling.in/media/social/<id>.jpg`. That path → 200, `image/jpeg`, `X-Content-Type-Options: nosniff`, `Cache-Control: public, max-age=31536000, immutable`, with bytes equal to the upload. Square → 200 `image/jpeg`. A conditional GET with the ETag → 304. The same checks passed again with `curl` against Waitress, using the post drawn in AC14 (`cmp` of the served card against the drawn file matched). |
| AC3 | PASS | The page contains `location.replace("/services/deep-cleaning/")` and `href=` to the target. In real Chrome (Playwright), opening `/go/2031-03-01-1/` landed on `/services/deep-cleaning/` ("AC deep cleaning in Hyderabad") at both phone and desktop widths. |
| AC4 | PASS | No header, a wrong token, the token minus its last character, the token plus one character, `Basic` scheme, no scheme, an empty Bearer, and the token in the query string all gave 401 with `WWW-Authenticate: Bearer`. The body never echoes the header. GET and DELETE without a token gave 401. The file list and post count did not change. With the token unset, set to 31 characters, or set to 40 spaces, POST, GET and DELETE all gave 403 while `/` and an existing `/go/` page gave 200. |
| AC5 | PASS | Every listed case gave 400 with the field named in `errors`: `2026-13-40-1`, `abc`, slot 0 (and slot 10, and 2031-02-30), a date different from the id, `kind: promo` or missing, and title 91. Every listed target was refused: `https://evil.example/`, `//evil.example/`, `/\evil.example`, `javascript:alert(1)`, `/services/repair`, `/services/repair/?x=1`, `/no-such-page/`. I also tried `#x`, `/services/../admin/`, `/admin/`, `/go/…/`, empty, null, a list, a leading space, upper case, `//` at the end, `%2F%2F`, and the full `https://arcooling.in/...` address: all refused. Too-long description, tag, headline, bullet, caption and hashtags, 4 bullets, bullets as a string, and a numeric title were refused too. A git id (`2026-11-13-1`) → 409, and a repeat server id → 409. A title of `<script>alert(1)</script>`, a description of `<img onerror>` and hashtags containing `</textarea><script>` were saved (201). They appear only escaped on the share page, the admin list and the admin detail page (the textarea cannot be broken out of). Telugu text was kept. |
| AC6 | PASS | A PNG named `.jpg`, a text file, swapped card and square, a valid 1200x630 JPEG padded with COM segments to 1.24 MB, a missing square, an empty file, a truncated header, and `FFD8FF` followed by random bytes all gave 400 with a plain message. A body declaring more than 3 MiB → 413 at the route (passed in check_site). Against Waitress, a 4.5 MB upload → **413 in 6 ms**, the same upload chunked → 413 in 6 ms, and without a token → 413. With upload file names `../../app.py` and `../../../etc/passwd`, the post was created (201) and the only new files were `social/card/<id>.jpg` and `social/square/<id>.jpg`. A sentinel `app.py` in the temp root was untouched, and no `.tmp-*` files were left behind. |
| AC7 | PASS | `store.py import --replace` on the throwaway content DB ("Replaced with 42 records"): the post and its picture still gave 200. I stopped the Waitress process and started a new one (a new PID): `/go/` and both pictures gave 200. Simulated update: I pushed a dummy commit to the stand-in origin and ran the modified `update.sh` ("Updated … 8e3c740 -> e3b8953"), then started the server from the updated code. `/go/` and both pictures still gave 200. The real server's 5-minute update was not tested (post-merge). |
| AC8 | PASS | The token list returned 13 posts (9 git + 4 server), newest first, with `source` "git" or "server" and the fields id, date, kind, target, title, source, share_url, plus `deleted_ids` (an agreed deviation). Without the token → 401. |
| AC9 | PASS | Logged out: `/admin/social`, `/admin/social/` and `/admin/social/<id>` → 302 to `/admin/login`, and a logged-out delete was refused. After a real form login, the dashboard shows the "Social posts" panel with counts. The list shows every post newest first, with Server and Git tags and thumbnails. The detail page shows both pictures, the "Open / save for Instagram" download link, the caption (newlines kept), the hashtags, the `/go/` link, the target, a CSRF field, a required checkbox and a JS `confirm()`. Git posts show "Stored in git: view only" with no delete button. A delete with no CSRF token or a forged one → 400, not deleted. A delete without the tick → not deleted. A delete of a git post → refused, and the git post still works. A proper delete → redirect with a "deleted" message. After that, `/go/` and both picture addresses → 404 and the files are gone. No Google tag on either page. At 390 px, scrollWidth = 390 on both pages (no sideways scroll). Screenshot checked. |
| AC10 | PASS | Token DELETE of a server post → 200, then `/go/` → 404. DELETE of `2026-11-13-1` → 403, and that post still works. An unknown id → 404. A second delete → 404. Re-creating a deleted id → 409 (coordinator decision 2). |
| AC11 | PASS | Captured app log and Waitress logs: only `Social post created/deleted <id>` lines. The token (full and first 16 characters) appears 0 times. No JPEG bytes or `JFIF` in the logs. |
| AC12 | PASS | See Regression: both tools pass, `_site/go/` holds the git ids only, and `/sitemap.xml` (app and build) has no `/go/`, `/media/` or `/api/`. |
| AC13 | PASS | `requirements.txt` is unchanged. Playwright is needed only by the posting task, not the server. The only new units are `ar-cooling-backup.service` (a oneshot) and `ar-cooling-backup.timer`, which is the exception the owner asked for (coordinator decision 1). |
| AC14 | PASS | In a fresh clone (`git clone --branch feature/social-posts-in-database`) I ran `make_social_posts.py --post /tmp/t-srv/post.json --out /tmp/t-srv/out --send` with `AR_SOCIAL_API_URL=http://127.0.0.1:18080` against `serve.py`. It drew `2031-03-01-1-card.jpg` (136 KB) and `-square.jpg` (225 KB), and I looked at both: correct branded layout. Then it printed `HTTP 201`. Afterwards `git status --short --ignored` showed only the ignored `__pycache__/` folders: clean. The AC2 checks then passed (see above). The tool also: re-send → 409; `--list` worked; with no token, a clear message and exit 1; `--out` inside the repo → refused, exit 1. |
| AC15 | NOT RUN, post-merge | Needs a real post on arcooling.in and the X, Facebook and LinkedIn post boxes. |

## Edge cases and extra security probes
- **Rate limit:** after 10 wrong tokens from one address, the next request gives 429 even with
  the right token (test client, and Waitress with curl). Another address is not affected.
  Correct requests are not counted.
- **Proxy:** `X-Forwarded-For` is ignored without `AR_BEHIND_PROXY`. On the server, ProxyFix
  `x_for=1` takes Caddy's own value.
- **Race:** 6 creates with the same id sent in parallel to Waitress gave one 201 and five
  409s. One set of pictures was saved and no temp files were left.
- **Upload size:** a chunked upload under the limit was accepted (201) by Waitress. A 2 MB
  extra form field was accepted at the transport level and refused by the field checks (400).
- **Paths:** traversal and bad-id URLs all gave 404: `/go/..%2F..%2Fapp.py/`,
  `/media/social/../posts.db`, `/media/social/posts.db`, `.JPG`, `.jpg.jpg`,
  `/media/social/card/<id>.jpg`, a git id under `/media/`, and DELETE of
  `..%2F..%2Fapp.py`.
- **Malformed requests:** the `post` field as non-JSON, as a JSON list, or a plain JSON body
  gave 400. PUT, and GET on `/api/social/posts/<id>`, gave 405.
- **API headers:** `no-store`, `nosniff`, `application/json`.
- **Admin:** an unknown post id redirects to the list.
- **Backup** (`social_posts.py backup`, temp folders, run against the live test server's
  folder):
  - With `--keep 2` over 3 dates, only the newest 2 folders remain, the pictures share inodes
    (link count 3), and the copied `posts.db` opens with the same rows.
  - A second run on the same day replaces that day's copy. A stale `.partial` folder is
    removed. With 7+ days only the newest 7 remain, and a non-dated folder (`notes`) is never
    removed.
  - Across filesystems (`/dev/shm`) it falls back to a plain copy: link count 1, content
    identical.
  - With no `posts.db` yet, it prints "nothing to back up", exits 0, and creates no folders.
- **Restore procedure** from `deploy/oracle/README.md`, tried locally without
  systemctl/chown: delete a post, stop the server, `cp -a --update=none card square …`, remove
  the WAL/SHM files, copy `posts.db`, start the server. The deleted post's `/go/` and both
  pictures gave 200 again. (coreutils 9.4 supports `--update=none`, the same as Ubuntu 24.04.)
- **systemd units (read, plus `systemd-analyze verify`):**
  - The only complaint was that `/opt/ar-cooling/.venv/bin/python` does not exist here, which
    is expected. `systemd-analyze calendar "*-*-* 02:30:00 Asia/Kolkata"` is valid (next run
    02:30 IST = 21:00 UTC).
  - The service runs as `arcooling`, with `EnvironmentFile` (read by systemd as root, so
    that works), `Nice`, idle I/O and `NoNewPrivileges`.
  - Hard links work as `arcooling` under `fs.protected_hardlinks=1`, because the app's user
    owns the pictures.
  - `setup.sh` creates `/var/backups/ar-cooling` (arcooling, mode 700) and installs and
    enables the timer.
  - On the server, the social folder resolves to `/var/lib/ar-cooling/social`, because the
    env file sets `AR_DATABASE_PATH` (on `main` too). That folder is inside the app service's
    `ReadWritePaths`.

## Defects
None must-fix.

1. **minor**: the caption box and buttons on the admin post page don't use the site font.
   `templates/admin_social_post.html` has `font: 14px/1.5 inherit` (textarea) and
   `font: 700 13px/1 inherit` (.button). `inherit` is not allowed inside the `font` shorthand,
   so browsers drop the whole rule.
   *Steps:* open `/admin/social/<server-id>` in Chrome.
   *Expected:* the caption is in the page font at 14px/1.5.
   *Actual:* it shows in the browser's default monospace font (seen in the phone screenshot).
   Cosmetic only; copying still works.
2. **minor**: the backup folder may be named after the previous day. `backup()` names the
   folder with `date.today()` in the server's local time zone, but the timer runs at 02:30
   India time. If the server clock is UTC (the usual Oracle Ubuntu default; not checked here),
   that is 21:00 UTC the day before, so the folder carries the previous date.
   *Expected:* the folder date matches the India date of the run.
   *Actual:* it is one day earlier. This does not affect the 7-copy rotation or restores.
3. **minor**: `python social_posts.py backup <root> --keep` with no number after `--keep`
   crashes with an `IndexError` traceback instead of a usage message. The systemd unit always
   passes a value, so this only affects someone typing the command by hand.

Notes, not defects:
- The token is safe only over HTTPS. Caddy's plain `http://` block (by IP) would carry it in
  clear text if someone set `AR_SOCIAL_API_URL` to `http://<IP>`. The default is `https://arcooling.in`.
- Failed token attempts are not logged. That is allowed (R6 asks only for ids), but it means
  a guessing attack would not show up in the journal.

## Post-merge checks still open
- AC1 live: `check_site.py --live` against arcooling.in.
- AC7 live: a server post survives one real 5-minute update.
- AC15: real link cards on X, Facebook and LinkedIn.
- Backup on the server: `sudo systemctl start ar-cooling-backup`, then
  `journalctl -u ar-cooling-backup -n 5`. Confirm the hard links (`stat -c %h`) and the
  folder date.

## Re-test after rework round 1 — PASS

### Environment
- Branch `feature/social-posts-in-database`, commit `4f3310b` (rework code in `4c03f08`).
  The working tree was clean before and after; no code was changed.
- Linux, the same throwaway venv in `/tmp` (from `requirements.txt`), system Chrome 158 through
  Playwright. Real Waitress (`serve.py`) on ports 18181/18182 with throwaway content,
  enquiries and social folders, a random 43-character token and a test-only admin login.
  No real customer data, no real admin password, no requests to the live server.
- Probe scripts: `/tmp/rt1/urls.py`, `redir.py`, `conn.py`, `browser.py`, `mk.py`, `del.py`,
  `off.py`, plus the earlier `/tmp/ttest/acc.py`.

### Regression
- `tools/check_site.py`: **ALL CHECKS PASSED** (137 PASS lines), including the new "Social
  posts sending tool" section and the static build. `static build has share pages for the 9
  git posts only` passed.
- `tools/build_static.py`: "Built 176 pages + 404 ... All internal links and sitemap OK".
  `_site/go/` holds the 9 git ids only. `git status` was clean afterwards.

### Rework items
| Item | Result | Evidence |
|---|---|---|
| https only (`check_url`) | PASS (one minor gap, defect R1) | `/tmp/rt1/urls.py`, 32 addresses. **Refused:** `http://localhost@evil.example`, `http://localhost.evil.example`, `http://127.0.0.1.evil.example`, `http://evil.example`, `http://arcooling.in`, `http://140.245.253.10`, `HTTP://evil.example`, `ftp://localhost`, `https://`, `https:///x`, `http://`, `localhost:8080`, `//arcooling.in`, `http://[::1` (broken), `http://127.0.0.2`, `http://0.0.0.0:8080`, `http://evil.example#@localhost`, `http://user:pw@evil.example`, `http://localhost:80@evil.example`, `javascript:`, `file:`. **Allowed:** `https://arcooling.in` (with or without a slash, upper case, spaces around it), `http://127.0.0.1:8080`, `http://localhost:18080`, `http://LOCALHOST:8080`, `http://[::1]:8080`. Also allowed: `http://evil.example\@localhost` and `http://evil.example@localhost:8080` (see R1). `make_social_posts.py --list` and `social_api.py list` with `http://localhost@evil.example` gave the plain message and exit 1. Nothing was sent, and the token was not in the output. |
| No redirects | PASS | `/tmp/rt1/redir.py`: a local server answered 301, 302, 303, 307 and 308 to `send`, `list_posts` and `delete` (15 cases), using the tool's real `OPENER`. Every case raised `ApiError` with "answered with a redirect (HTTP nnn) to …/moved/…". The server got exactly one request per call (POST, GET or DELETE as sent), and the `/moved/` target was **never** requested. The token was not in any message. The CLI gave exit 1 and its output had no token. `OPENER.handlers` contains `NoRedirects`. Not tested: a redirect over real https (no TLS test server). The handler does not depend on the scheme. |
| Wrong-token log line | PASS | Waitress log after 7 wrong headers, a query-string token, an `x` token and a `nope` token: exactly 10 lines `WARNING ar_cooling.social: Social API: wrong token from 127.0.0.1 at 2026-12-28T19:38:10+05:30`. The full token appears 0 times, its first 16 characters 0 times, and the sent values (`wrong-…`, `Basic`, `nope`) 0 times. After the 10th failure, the right token and 3 more wrong ones all gave 429, and **no further log lines** were written (still 10). With the API switched off (403), no line is written. The extra address and time go beyond R6; the coordinator accepted this. |
| TZ in backup service | PASS | `ar-cooling-backup.service` has `Environment=TZ=Asia/Kolkata`. `systemd-analyze verify` only complains about the missing `/opt/ar-cooling/.venv/bin/python`, as expected here. Neither `setup.sh` nor `.env.example` sets `TZ`, so `EnvironmentFile` (which would win) does not override it. I simulated the 02:34 IST run (21:04 UTC on 4 Jan) through `backup()` with `date.today()` pinned to that moment: with `TZ=UTC` the folder was `2027-01-04` (the old defect), and with `TZ=Asia/Kolkata` it was `2027-01-05`. |
| `--keep` / `--date` with no value | PASS | `backup /tmp/rt1/bk` with `--keep`, `--date`, `--keep abc`, `--date 2027-13-01`, `--keep 3 --date`, `--date 2027-01-05 --keep`: each printed "--keep needs a number and --date a date (YYYY-MM-DD)." and the usage text, then exited 2. No traceback, and no folder created. `--keep 2 --date 2027-01-05` worked (exit 0). `--keep 0` and `--keep -1` still keep that night's copy. `backup` with no folder → usage, exit 2. |
| Admin caption font (real Chrome) | PASS | Chrome 158 at 390 px and 1366 px, `/admin/social/2031-04-02-1`, computed styles: the textarea is `Inter, system-ui, …` 14px with a 21px line height (= 1.5); `.button` and `.button.danger` are `Inter, …` 13px, weight 700, 13px line height. Both match `body`'s font family. The markup no longer has any `font: … inherit` shorthand. Page width is 390 at phone size (no sideways scroll). Screenshot `/tmp/rt1/detail-phone.png` checked: the caption is in the site font. |
| Restore steps | PASS | Read against the backup layout: `ExecStart` writes to `/var/backups/ar-cooling/social/<date>/{posts.db,card/,square/}`, which matches the README paths. The example date appears in exactly the 3 places the text says. Every command has `sudo` and a full path, with no `cd`. Simulation in `/tmp/rt1/var` (the README commands extracted from the file, `/var/` rewritten to the sandbox, `systemctl` = stop/start Waitress, `chown` skipped because I am not root): create post → `backup --date 2027-01-05` (pictures link count 2) → API delete (`/go/` 404) → ran the commands in order, each with exit 0 → `/go/2031-04-02-1/` and both pictures 200 again. `social-before-restore` held the before-restore state. |

### Core API and security probes (re-run)
- **Waitress + curl:**
  - Create → 201 with the share, card and square URLs. A re-send → 409.
  - `/go/` → 200, with an escaped `<b>` and Telugu text in the title. og:image is the
    `/media/` card, and the page redirects with `location.replace("/services/repair/")`.
  - Card → 200 `image/jpeg`, nosniff, `public, max-age=31536000, immutable`, with the same
    bytes as the upload. Square → 200.
  - The token list gave 10 posts, server first. A git-post DELETE → 403.
  - A 4.5 MB upload → 413 in 11 ms, and the same upload chunked → 413.
- **Auth:**
  - No header, wrong token, token minus or plus one character, `Basic`, no scheme, empty
    Bearer, and the token in the query string all gave 401, with
    `WWW-Authenticate: Bearer` and `no-store`. The body never echoes the token.
  - After 10 failures → 429, even with the right token.
  - Token unset, 31 characters, or 40 spaces → 403 for GET, POST and DELETE. `/` and the git
    `/go/` page still gave 200, an unknown `/go/` gave 404, and no trailing slash gave 308.
- **Admin (curl with a cookie jar):**
  - Logged out, `/admin/social` and its detail page → 302 to login, and a delete → 400.
  - Logged in, a delete with no CSRF or a forged CSRF → 400, without the tick → not deleted,
    and a git post → not deleted (it still works).
  - A proper delete → 302 to the list, then `/go/` and both pictures → 404 and the files are
    gone.
  - The server log has only the created/deleted ids and the wrong-token lines.
- **`/tmp/ttest/acc.py` (150 probes):** 148 PASS, 2 FAIL. Both failures also occur, exactly the
  same, on the pre-rework commit `8e3c740` (run in a temporary worktree), so they are not
  regressions. They are faults in my script, not in the app:
  - "AC5 nothing saved": the last case in that block is not a bad request. The test client
    rebuilds the multipart header, so it is a valid post (201).
  - "Content-Length > 3MiB (route)": the test client overwrites `Content-Length`.
  - The 413 itself is shown by check_site's route check and by Waitress above.

### Defects (re-test)
No must-fix or should-fix defects. Defects 1–3 from the first round are fixed.

R1. **minor**: `check_url` accepts `http://evil.example\@localhost`. Python's `urlsplit` takes
   the host as `localhost`. urllib, though, passes the whole `evil.example\@localhost` to DNS,
   which fails, so nothing is sent when there is no proxy (`/tmp/rt1/conn.py`:
   `connect -> ('evil.example\\@localhost', 8080)`). A plain-http request could reach
   `evil.example` only if it went through an HTTP proxy that reads the backslash the way
   browsers do. The address is set by the owner, not by visitors.
   *Steps:* `check_url("http://evil.example\\@localhost")`.
   *Expected:* refused (no user-info or backslash in a plain-http address).
   *Actual:* allowed.
   The same applies to `http://anything@localhost:8080`: it is allowed but can never connect
   (a confusing "could not reach" error, no leak).

Notes, not defects:
- Restore step 2 copies the live folder aside while the website is still running. Posts are
  written rarely, and `cp -a` also takes the WAL file, so this is fine in practice. Doing it
  after `systemctl stop` would make the copy certain to be consistent.
- `sudo ls /var/backups/ar-cooling/social` gives "No such file" until the first nightly copy
  has run.
- `check_url`'s refusal message repeats the address as typed. If someone ever put a password
  in that address (`http://user:pw@…`), it would be printed. The real token is never in it.

### Verdict
**PASS.** check_site.py and build_static.py pass, every rework item works as described, and
the core API and security probes show no regression. One minor defect (R1) remains. It is not
blocking.
