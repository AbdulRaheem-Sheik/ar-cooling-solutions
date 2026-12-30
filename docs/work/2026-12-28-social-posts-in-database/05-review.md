# Review: Social posts stored on the live server (no git commit per post) — APPROVE

Branch `feature/social-posts-in-database` (commits `181ae16`, `8e3c740`) against `main`.

## Summary
The change does what the requirements and owner decisions ask for, and it follows the design
closely. The deviations listed in 03 are all reasonable, and two of them improve on the design:
the backup runs as `arcooling`, and `deleted_ids` is returned to the task. New posts live in
their own SQLite file and picture folder under `/var/lib/ar-cooling/social`.
`store.py import --replace` and the 5-minute update cannot reach that folder. Git posts
render byte for byte as before: a single expression changed, and the tester diffed all 9 pages.

Security is good:
- **Token:** Bearer header only. It is compared as sha256 digests with `hmac.compare_digest`.
  The API is off when the token is unset or shorter than 32 characters. A blocked address is
  checked before any comparison. The token is never echoed or logged.
- **Uploads:** Waitress caps every request at 3 MiB, and the route reads at most 1 MiB + 1
  byte per picture. JPEG content and exact sizes are checked with a small stdlib parser.
  Stored file names come only from the checked id.
- **Redirects:** a target is accepted only if it exactly matches a sitemap path, so `/go/`
  cannot send visitors to another site.
- **Admin:** every admin route has `@admin_required`. Delete is a POST covered by the global
  `CSRFProtect`, and it also needs the `confirm=yes` box.
- **Escaping:** all output is escaped (Jinja autoescape and `html.escape`).
- **Packages, data and SEO:** no new packages. The commits contain no `data/` changes and
  carry the required trailer. `/go/`, `/media/` and `/api/` stay out of the sitemap,
  `robots.txt` is unchanged, and the share pages keep `noindex, follow` with the canonical
  link and the redirect.

The memory cost is negligible for the 1 GB server. The only new unit is the nightly oneshot
the owner asked for.

None of the findings blocks the merge. Two of them affect the owner directly: the restore
steps in the README fail with "Permission denied" as written (finding 1), and the client
would send the token in clear text if given an `http://` address (finding 2). Both are cheap
to fix, and I recommend fixing them before or soon after the merge.

## Findings

1. **[should-fix]** `deploy/oracle/README.md:223`: the restore steps start with
   `cd /var/backups/ar-cooling/social/<date>`. That command runs as `ubuntu`, not root, but
   `setup.sh` creates `/var/backups/ar-cooling` as `arcooling`, mode 700. The `cd` fails with
   "Permission denied", and the relative `sudo cp ... card square` that follows then fails
   too. A non-developer owner would hit this in the middle of a recovery. The tester's local
   restore did not catch it because it ran as a single user without the real owners and
   modes.
   → Use absolute paths with `sudo`. Add a step to find the date
   (`sudo ls /var/backups/ar-cooling/social`), then
   `sudo cp -a --update=none /var/backups/ar-cooling/social/<date>/card /var/backups/ar-cooling/social/<date>/square /var/lib/ar-cooling/social/`
   and `sudo cp /var/backups/ar-cooling/social/<date>/posts.db /var/lib/ar-cooling/social/posts.db`.
   For "copy the current folder aside first" (line 231), give the actual command:
   `sudo cp -a /var/lib/ar-cooling/social /var/lib/ar-cooling/social-before-restore`.

2. **[should-fix]** `tools/social_api.py:30` and `:64`: the client accepts any
   `AR_SOCIAL_API_URL` and follows redirects with Python's default opener. Two problems
   follow from this:
   - **Token in clear text.** If the URL were ever set to `http://arcooling.in` or
     `http://140.245.253.10`, the token would cross the internet unencrypted. The Caddyfile's
     plain `http://` block proxies straight to the app, so the request would even succeed.
   - **Token sent on, and false success.** urllib copies `Authorization` onto the redirected
     request (whatever the new host) and turns a POST that gets a 301 or 302 into a GET.
     With `https://www.arcooling.in`, Caddy answers 301. The send would become
     `GET /api/social/posts` on the real site, which answers 200 with the post list.
     `show()` would then report success although nothing was saved.

   → In `base_url()`, refuse anything that is not `https://`, except `http://127.0.0.1`,
   `http://localhost` and `http://[::1]` for local tests. Open requests with an opener whose
   redirect handler returns `None` (no redirects followed), and treat 3xx as an error. As
   defence in depth on the server, `social_api_auth` could refuse requests with 403 when
   `AR_BEHIND_PROXY=1` and `not request.is_secure` (ProxyFix already sets `x_proto`). Even
   then, a token sent over plain http has already crossed the internet, so the client-side
   check is the one that matters.

3. **[should-fix]** `social_posts.py:376` and `deploy/oracle/ar-cooling-backup.service:17`:
   the backup folder is named with `date.today()` in the server's time zone. The tester
   reported this as defect 2. The Oracle Ubuntu image runs in UTC, so the 02:30 IST run
   (21:00 UTC) names each copy after the previous day. That makes the restore step "pick the
   night's copy" confusing.
   → Add `Environment=TZ=Asia/Kolkata` to the `[Service]` section of the unit. This is a
   one-line fix and needs no code change.

4. **[nit]** `social_posts.py:424`: `backup <root> --keep` with no number after it crashes
   with an `IndexError` traceback (tester defect 3). `--date` has the same problem. The
   systemd unit always passes a value. → Catch `IndexError`/`ValueError` and print the usage
   text.

5. **[nit]** `templates/admin_social_post.html:22` and `:27`: `inherit` is not allowed inside
   the `font` shorthand, so browsers drop both rules (tester defect 1). The caption box shows
   in the default monospace font. → Use `font-family: inherit; font-size: 14px;
   line-height: 1.5;` (and the same for `.button`).

6. **[nit]** `app.py:815` (`find_social_post`) and `app.py:1450` (`social_api_delete`): a
   server post whose id is also in git ("shadowed") can be neither opened nor deleted, in the
   admin or through the API. That is harmless, because nothing serves it, and it is very
   unlikely now that `posts.json` takes no new posts. The list marks it, but the warning
   gives the owner no action to take. → Leave as is, or add a line to the README.

7. **[nit]** `app.py:1362` (`social_api_auth`): failed token attempts are not logged, so a
   guessing attempt would not show in the journal. This is consistent with R6, which allows
   id log lines only, and the rate limit already covers the risk. → Optional: log
   "Social API: wrong token (address blocked)" once, when an address reaches the limit. Log
   no token material.

8. **[nit]** `tools/check_site.py` (`check_social`): the backup test's `tempfile.mkdtemp`
   folder is never removed. → Wrap it in `TemporaryDirectory`.

I checked these points and found no problem:
- **Open redirect:** an exact match against `sitemap_paths()` blocks `//`, `\`, schemes,
  queries and unknown pages.
- **Path traversal:** the `/media/` and `/go/` ids go through `valid_id` before any path is
  built, and uploaded file names are never used.
- **Temp files on failure:** `create()` cleans them up and keeps the first post's files on a
  race; the parallel test confirmed this.
- **Parser bounds:** `jpeg_size` checks every read against the data length and always moves
  forward.
- **Caching:** `Cache-Control: no-store` on API answers; `immutable` only on pictures, which
  never change.
- **Admin pages:** no Google tag, and `noindex, nofollow` on both.
- **WAL side files:** the backup runs as `arcooling`, so it creates no root-owned `-wal`/`-shm`
  files. Hard links work under `protected_hardlinks`.
- **Upload limit:** the site-wide 3 MiB Waitress limit affects no other form, because the
  site has no other file upload.

## Requirements check
- R1: met (`render_share_page` byte-identical for git posts; picture paths unchanged)
- R2: met (`get_all_social_posts`; `social_taken_ids` = git ∪ server ∪ deleted)
- R3: met
- R4: met
- R5: met (constant-time digest compare; 10 failures / 15 min → 429, checked before the compare)
- R6: met (header only; no echo; logs carry ids only). Finding 2 is a client-side hardening gap,
  not a breach of R6.
- R7: met (exact sitemap match; lengths; unknown keys ignored and reported; 409 for repeats)
- R8: met (content-checked JPEG, exact sizes, 1 MiB per picture, 3 MiB in Waitress and in the
  route, names from the id)
- R9: met (`/var/lib/ar-cooling/social`, inside the service's `ReadWritePaths`)
- R10: met (`/media/social/...`, `image/jpeg`, nosniff, a one-year immutable cache)
- R11: met (plus `deleted_ids`, an agreed deviation)
- R12: met (`--post/--out/--send`; refuses an `--out` inside the repo; token from env only)
- R13: met
- R14: met
- R15: met (CSRF, required checkbox, JS confirm, server-side `confirm=yes`; git posts read-only)
- R16: met
- R17: met (separate file; `import --replace` checked in check_site and by the tester)
- R18: met. The only new unit is the backup oneshot and timer, the exception decided by the
  coordinator.
- R19: met
- R20: met
- R21: met (42 new checks)
- R22: met, but the restore steps need finding 1 fixed to work as written.
- Owner decision 2 (nightly backup, 7 days, light): met; finding 3 is about the folder dates.

## Notes for deployment
- **Merging turns on the code only.** The API stays off (403) until the token is set, and
  the rest of the site is unaffected. The first `/go/` request with an unknown, well-formed id
  or the first admin dashboard view creates `/var/lib/ar-cooling/social/`. This is expected.
- **Owner steps, in order:**
  1. Generate the token **on the server** and add `AR_SOCIAL_API_TOKEN=` to
     `/etc/ar-cooling.env`. The existing env file does not get the new commented block,
     because `setup.sh` writes the template only when the file is missing.
  2. Run `sudo bash /opt/ar-cooling/deploy/oracle/setup.sh arcooling.in main`. This installs
     the backup timer, creates `/var/backups/ar-cooling` and restarts the app.
  3. Run `sudo systemctl start ar-cooling-backup` and check
     `journalctl -u ar-cooling-backup -n 5`. It prints "nothing to back up" until the first
     post exists.
  4. Add `arcooling.in` to the task's allowed domains, and put the token in the task's secret
     or environment settings only. Make sure the task uses the default
     `https://arcooling.in`, never `http://` or `www.` (see finding 2).
  5. Update the posting task's instructions: use `--post … --send` and `--list`, and stop
     editing `posts.json` and `plan.json`.
- **Post-merge checks still open:**
  - `tools/check_site.py --live` (AC1 live).
  - One real post survives a 5-minute update (AC7).
  - The link card shows in X, Facebook and LinkedIn (AC15).
  - On the first backup, the hard links share an inode (`stat -c %h`) and the folder date is
    as expected (see finding 3).
- **Watch:**
  - Disk use, about 0.5 GB a year: `du -sh /var/lib/ar-cooling`, `df -h /`.
  - The nightly copy is on the same disk. The off-server copy to the PC (README "Copy
    everything to your PC") is still the only protection if the server is lost. It contains
    customers' enquiry details, so keep it private.
- **Rollback:** reverting the merge removes the API, admin pages and `/media/` routes, and
  server posts then give 404. Their data stays in `/var/lib/ar-cooling/social` and comes back
  when the code is restored. To stop the timer:
  `sudo systemctl disable --now ar-cooling-backup.timer`.

---

# Re-review after rework round 1 — APPROVE

Rework diff `8e3c740..4f3310b` (code in `4c03f08`), read together with "Rework round 1" in
03-implementation.md and "Re-test after rework round 1" in 04-test-report.md (PASS).

## Summary
All three should-fix findings are fixed, and so are nits 4, 5, 7 and 8. Nit 6 is left as is,
which the first review allowed. The changes are small and stay inside the files the findings
named. `tools/check_site.py` gains real checks for each fix: refused and allowed URLs, a
local redirecting server, the exact form of the log line, the temp folder being removed,
and the option errors. The developer's mutation test, which turned redirects back on and
saw the check fail, shows the redirect check really tests something. There are no new
packages and no `data/` changes, and all four commits on the branch carry the trailer. The
public URLs, `/go/<id>/` and the static build are unchanged (the tester's build: 176 pages,
9 git share pages).

The wrong-token log line (address and time) is a change to R6 that the coordinator accepted.
It logs nothing that was sent, and the rate limit caps it at 10 lines per address per
15 minutes, because blocked requests return before the line. That is acceptable.

## Should-fix items from the first review
1. **Restore steps (finding 1): resolved.** `deploy/oracle/README.md` restore section: every
   command uses `sudo` and a full path, and there is no `cd`. Step 1 finds the date folder.
   Step 2 gives the real "copy aside" command. Step 3 uses one example date in the three
   places it appears. The paths match `ExecStart`. `cp --update=none` needs coreutils 9.3 or
   newer, and Ubuntu 24.04 ships 9.4. The tester ran the extracted commands in a sandbox, and
   the deleted post came back.
2. **Token over http / redirects (finding 2): resolved.**
   - `tools/social_api.py` `check_url`: only `https://` with a host, or `http://` to
     127.0.0.1, localhost or ::1, is accepted. `http://arcooling.in`, the IP address and
     `localhost.evil.example` are refused.
   - `OPENER` with `NoRedirects`: a 3xx becomes an `ApiError` that names the code and the
     `Location`. The token is not followed to the new address, and a POST cannot turn into
     a GET that looks like success.
   - Neither error message contains the token.
3. **Backup folder date (finding 3): resolved.** `deploy/oracle/ar-cooling-backup.service`
   now has `Environment=TZ=Asia/Kolkata`. `/etc/ar-cooling.env` does not set `TZ`, so it
   does not override this. The tester's run at a pinned 21:04 UTC gave the India date.

Nits: `--keep`/`--date` with no value now print the usage text and exit 2 (`social_posts.py`
`_cli`). The admin font rules are valid CSS, and Chrome confirms the site font. The backup
test uses a `TemporaryDirectory` on the same disk, so the hard links are still tested. The
wrong-token line is the nit 7 suggestion, with the coordinator's address-and-time variant.

## Findings (rework round 1)
1. **[nit]** `tools/social_api.py:40` (`check_url`), tester defect R1: the check reads the
   host the way `urllib.parse.urlsplit` does (the part after the last `@`). The connection
   is opened by `urllib.request`, which reads the host differently. So
   `http://evil.example\@localhost` and `http://evil.example@localhost:8080` pass the check.
   **R1 is not a must-fix.** I checked what actually happens with these addresses (Python
   3.13, connection stubbed, nothing sent). `urllib.request` tries to connect to the literal
   host `evil.example\@localhost` (or `evil.example@localhost`). That is not a name DNS can
   resolve: its last label, `example\@localhost`, is not a real top-level domain and nobody
   can register one. So the call fails with "Could not reach …". The token would not go to
   `evil.example`, and it would not cross the internet in plain text. On top of that, the
   address comes only from the owner's own task settings, not from visitors or other
   outside input.
   → Optional hardening, any time: in `check_url`, refuse any address whose network part
   (`parts.netloc`) contains `@` or `\`. The API needs no user name in the address. Add both
   examples to the `refused` list in `check_social_client`.
2. **[nit]** `app.py:1382`: the time in the wrong-token line uses the server's local zone.
   On the live server that is UTC (`+00:00`), while the rest of the app uses India time
   (`enquiries.IST`). The journal stamps each line anyway, so nothing is lost.
   → Optional: `datetime.now(enquiries.IST)`.

## Requirements check (changes since the first review)
- R6: met, with the change the coordinator accepted (the wrong-token line carries the
  address and time, never what was sent). The client-side gap from finding 2 is closed.
- R22: met. The restore steps now work as written.
- Owner decision 2 (nightly backup): met. The folders carry the India date of the night.
- R12: still met. The `--send` and `--list` paths go through `check_url` and `OPENER`.
- All the other R# are unchanged from the first review: met.

## Notes for deployment
- **Uncommitted test report.** The "Re-test after rework round 1" section of
  `04-test-report.md` is uncommitted in the working tree. Commit it (docs only, staged by
  name) before the PR is merged, so the task folder is complete.
- The owner steps in the first review's notes still apply. Step 2 (`setup.sh`) installs the
  updated backup unit with the India time zone. If the unit was installed before this
  rework, `setup.sh` (or `sudo systemctl daemon-reload`) picks up the change.
- After the first nightly run, check that the folder under `/var/backups/ar-cooling/social`
  is named with that night's India date.
- `sudo journalctl -u ar-cooling | grep "wrong token"` now shows refused attempts. If lines
  appear from the posting task's address, its token setting is out of date.
- The task's `AR_SOCIAL_API_URL` must be exactly `https://arcooling.in`, or left unset. A
  `www.` or `http://` address now stops with a clear message instead of failing silently.
