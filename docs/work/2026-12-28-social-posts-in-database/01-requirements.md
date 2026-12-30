# Social posts stored on the live server (no git commit per post)

## Goal
"The daily posting task should add each new post and its two pictures straight to the live
website, so I don't have to merge a pull request three times a day. Every link I have
already shared must keep working."

## Users & context
- **The scheduled posting task** (a cloud session, Linux, Python + Playwright). It can clone
  the repo but cannot push. It can make HTTPS requests only to sites allowed in its network
  settings. It draws the two pictures for each post (1200x630 share card, 1080x1080 square),
  3 posts a day.
- **The owner's laptop browser** (Claude desktop app's built-in browser, signed in to X,
  Facebook, LinkedIn). It posts the `https://arcooling.in/go/<id>/` link. It **cannot upload
  files** from the cloud session.
- **The owner**, by hand, on phone or laptop: posts to Instagram from the square picture, and
  checks or removes posts in `/admin`.
- **Visitors and social networks**: X, Facebook and LinkedIn fetch `/go/<id>/` to build the
  link card (og:image / twitter:image); people who click get sent on to the post's page,
  mostly on phones.

## Current behaviour
- Posts are a list in `data/social/posts.json` (9 posts in this copy, ids `2026-11-13-1` …
  `2026-11-16-2`; the copy on `main` may have more). Fields: `id, date, kind, target, title,
  description, image, photo, photo_position/photo_fit, tag, headline, bullets, caption,
  hashtags`.
- Pictures are in git: `static/images/social/<image>` (card) and
  `static/images/social/square/<image>` (square), drawn by `tools/make_social_posts.py`,
  which reads `posts.json` and writes into `static/images/social/`.
- `app.py` reads the JSON file on every request (`get_social_posts`), and `/go/<post_id>/`
  (`share_page`) returns 404 unless the post exists and its card picture exists.
  `render_share_page` builds the page: og/twitter tags pointing at
  `https://arcooling.in/static/images/social/<image>`, `noindex`, canonical = the target
  page, and a script + link sending the visitor to `target`. `target` is not validated today
  (only HTML-escaped); it is trusted because it comes from git.
- `tools/build_static.py` (`build_share_pages`) writes a `/go/<id>/` page per post into the
  GitHub Pages copy and stops the build if a picture is missing; `static/images/social` is
  always copied. `tools/check_site.py` checks every share page and that an unknown id is 404.
- So a new post goes live only when it is merged to `main` (the server pulls every 5 minutes,
  `deploy/oracle/update.sh`). The project rule is that only the owner merges.
- Server data that survives updates lives in `/var/lib/ar-cooling/` (content database
  `ar_cooling.db`, enquiries `enquiries.db`); the code is in `/opt/ar-cooling` and is reset to
  `main` on every update. There is **no automatic backup**: `deploy/oracle/README.md` gives
  manual `scp` commands.
- Admin (`/admin`) is a session login from `AR_ADMIN_USERNAME` / `AR_ADMIN_PASSWORD`; admin
  forms carry a CSRF token. There is no admin page for social posts today.
- `store.py import --replace` deletes **all** records in the content database before
  re-importing `data/`.
- `data/social/plan.json` (the rolling topic plan, also in git) is read by the posting task
  to avoid repeating a topic within 14 days.
- I could not open the live site from this session (the fetch tool refused the address), so
  this is based on the code. The tester should confirm the live `/go/` pages for the existing
  ids before and after the change.

## How new posts get onto the server: options
| Option | Works from the cloud task? | Effort / weight | Verdict |
|---|---|---|---|
| **A. Private web address (API) on arcooling.in, protected by a long secret token** kept in `/etc/ar-cooling.env` and in the task's secret settings. The task sends the post text and both pictures over HTTPS. | Yes, if `arcooling.in` is in the task's allowed network list | Small; no new services | **Recommended default** |
| B. Admin web page with an "Add post" upload form | No: the laptop browser cannot upload files from the cloud | Small | Not for the daily task; maybe later as a manual fallback (out of scope) |
| C. Server draws the pictures itself (task sends text only) | Yes | Needs Chrome/Playwright on a 1 GB server | Rejected: too heavy |
| D. Task pushes to another branch or repo that the server pulls | Needs push rights; still git | Medium | Rejected: the owner chose to move off git |

## Requirements

**Existing posts**
- R1. Every post in `data/social/posts.json` on `main` at release time keeps working at the
  same `https://arcooling.in/go/<id>/` address, with the same title, description, target and
  picture address (`/static/images/social/<image>`). The pictures already in git stay where
  they are.
- R2. Posts that are in git and posts created on the server appear together as one list (in
  the admin page and to the task). An id can only exist once across both.

**Creating a post (task, Option A)**
- R3. There is an admin-only way to create a post over HTTPS that needs no login page and no
  git commit: a request carrying a secret token, the post's details and its two pictures. The
  post works at `/go/<id>/` immediately (within seconds), with no restart.
- R4. The token is set in the server's environment file (`/etc/ar-cooling.env`), at least 32
  characters. If it is not set or too short, the creation address is switched off (refuses
  every request) and the rest of the site works normally.
- R5. A request with a missing or wrong token is refused (HTTP 401/403), changes nothing, and
  the token is compared in a way that does not leak it through timing. Repeated failures from
  one address are slowed down or blocked (same spirit as the enquiry rate limit).
- R6. The token never appears in git, in page HTML, in error messages or in server logs.
  Logs may record "social post created/deleted <id>" only.
- R7. Validation, each failure refused with a clear plain-English message and nothing saved:
  - **id**: format `YYYY-MM-DD-N` (N = 1 to 9), a real date, not already used (git or server).
    A repeat of an existing id is refused (HTTP 409) so a retried request never makes a
    duplicate.
  - **date**: a real date equal to the date in the id.
  - **kind**: one of `service`, `sales`, `spare parts`.
  - **target**: must be one of the site's own public pages, written as a path with a
    trailing slash (for example `/services/repair/`), i.e. a page that is in the sitemap.
    Anything else is refused, including full addresses (`https://…`), `//other.site/`,
    backslashes, `javascript:`, query strings, and pages that don't exist. (This prevents
    `/go/` being used to send people to another site.)
  - **text lengths** (proposed): title 1–90 characters, description 1–200, tag up to 30,
    headline up to 90, up to 3 bullets of up to 80 each, caption up to 2,200 (Instagram's
    limit), hashtags up to 300. No HTML is interpreted anywhere it is shown.
  - Unknown extra fields are ignored or refused, never stored as page content.
- R8. Pictures:
  - Exactly two per post: the share card and the square picture.
  - Must really be JPEG files (checked from the file's content, not its name), share card
    exactly 1200x630 and square exactly 1080x1080 (the share page tells the networks
    1200x630).
  - Each at most 1 MB; the whole request at most 3 MB, refused early so a large upload cannot
    use up the server's memory.
  - The server chooses the stored file names from the post id; names sent by the task are
    never used as paths.
- R9. Pictures are stored on the server outside the code folder, alongside the other server
  data in `/var/lib/ar-cooling/`, and survive the 5-minute update, app restarts and server
  reboots. Post details are stored there too (database or file is the architect's choice).
- R10. Each new picture has a public address on `https://arcooling.in` that never changes once
  the post is created, is served as `image/jpeg` (with no content-type guessing by the
  browser), and can be cached for a long time. The share page's og:image and twitter:image
  point at the share card's address. The square picture's address is also public so the
  owner can open and save it for Instagram.
- R11. The task can also fetch a token-protected list of all posts (id, date, kind, target,
  title) so it can avoid repeating a topic and avoid reusing an id without reading git.
- R12. `tools/make_social_posts.py` (or a small companion command) can draw the two pictures
  for a post given as input, into a chosen folder, and send the post to the server, without
  editing `posts.json` or anything else in the repo. It reads the server address from a
  setting and the token from an environment variable, never from a file in git.

**Admin page**
- R13. `/admin` links to a "Social posts" page (login required) listing every post, newest
  first: date, id, kind, title, target, where it is stored (git or server), and a small
  share-card picture.
- R14. Opening a post shows both pictures (with a way to open/save the square one), title,
  description, caption and hashtags (easy to copy for Instagram), the `/go/<id>/` link and
  the target page.
- R15. The admin can delete a server post after a confirmation that warns "links already
  shared for this post will stop working". Deleting removes the post and its two pictures;
  `/go/<id>/` then gives 404. Delete is a form post with the admin CSRF token. Posts that are
  in git are shown as read-only (removing them stays a git change).
- R16. The task can delete a server post it created by mistake, using the token (same rules
  as R15, no git posts).

**Safety of existing data and the server**
- R17. Re-importing content (`store.py import`, including `--replace`) and the 5-minute update
  never delete or change server-created posts or their pictures.
- R18. No new heavy dependencies (no image library needed on the server unless already
  installed and small), no background workers or scheduled jobs on the server.
- R19. The share page keeps its current behaviour: `noindex, follow`, canonical = target page,
  redirect to the target, `/go/` stays out of the sitemap.

**Builds, checks and docs**
- R20. `tools/build_static.py` still passes using only what is in git (the GitHub Pages copy
  will contain only the git posts; server posts exist only on the live site, which is fine
  because GitHub Pages is no longer what visitors see).
- R21. `tools/check_site.py` covers the new behaviour against a throwaway local database and
  folder (never the live server): create, list, share page, picture content type, delete, and
  the refusals in R5, R7 and R8.
- R22. `deploy/oracle/README.md` and `README.md` explain in plain words: how to set the token
  on the server, how to set it in the posting task, where posts and pictures are kept, how
  to back them up (one copy of `/var/lib/ar-cooling/` covers everything; enquiries stay
  private), and that `posts.json` is no longer where new posts go.

## Acceptance criteria
- AC1. Locally, before and after the change, each id in `data/social/posts.json` returns 200
  at `/go/<id>/` with identical HTML (same og:image, twitter:image, canonical and redirect
  target). After release, the same holds on `https://arcooling.in` (`check_site.py --live`).
- AC2. With the token set, a valid create request (two correct JPEGs, valid fields) returns
  success; `/go/<new-id>/` returns 200 straight away, its og:image and twitter:image are an
  `https://arcooling.in/...` address that returns 200 with `Content-Type: image/jpeg` and
  `X-Content-Type-Options: nosniff`; the square picture's address also returns 200.
- AC3. Visiting `/go/<new-id>/` in a browser lands on the target page.
- AC4. No token, a wrong token, and a token that is a prefix of the right one are all refused
  with 401/403 and nothing is saved. With the token unset (or under 32 characters) every
  create/list/delete request is refused and the public pages still work.
- AC5. Each of these is refused with a clear message and nothing saved: id `2026-13-40-1`,
  id `abc`, id with slot `0`, a date that differs from the id, an existing git id (e.g.
  `2026-11-13-1`), a repeat of a server id (409), kind `promo`, targets
  `https://evil.example/`, `//evil.example/`, `/\evil.example`, `javascript:alert(1)`,
  `/services/repair` (no slash), `/services/repair/?x=1`, `/no-such-page/`; a title of 91
  characters; a title containing `<script>` is stored but shown as plain text everywhere.
- AC6. Pictures refused: a PNG renamed `.jpg`, a text file, a 1200x630 card swapped with the
  square (wrong sizes), a JPEG over 1 MB, a request over 3 MB (refused without the server
  reading it all), a file name like `../../app.py` (the stored name is still made from the id
  and nothing outside the pictures folder is touched).
- AC7. After creating a post: restart the app, and separately run the update script with a new
  commit and run `store.py import --replace` on a test database; the post and its pictures
  are still there and `/go/<id>/` still works.
- AC8. The token-protected list returns git and server posts together; without the token it is
  refused.
- AC9. `/admin` → Social posts: logged out redirects to login; logged in lists all posts newest
  first with storage shown; a post's page shows both pictures, caption and hashtags. Deleting
  a server post asks for confirmation, then `/go/<id>/` gives 404 and both picture addresses
  give 404. Git posts have no delete button. A delete without the CSRF token is refused.
- AC10. The task's token delete works for a server post and is refused for a git post.
- AC11. Server logs from AC2–AC10 contain post ids but never the token or picture data.
- AC12. `tools/check_site.py` and `tools/build_static.py` pass; the static build contains
  `/go/<id>/` pages for the git posts only; `/sitemap.xml` has no `/go/` address.
- AC13. `requirements.txt` gains no heavy package; the server runs no new service or timer.
- AC14. The drawing tool, run in a fresh clone with no git changes afterwards
  (`git status` clean), draws both pictures for an example post and sends it to a local test
  server, where AC2 then passes.
- AC15. After release, one real post created by the task shows its branded card when the
  `/go/<id>/` link is pasted into X, Facebook and LinkedIn post boxes.

## Out of scope
- Posting to X, Facebook, LinkedIn or Instagram automatically from the server.
- Editing a post's text or replacing its pictures (delete and create again with a new id;
  a new id also avoids the networks' cached old card).
- An admin upload form for adding posts by hand (Option B).
- Moving the existing git posts' pictures out of git, or deleting git posts from the admin.
- Automatic off-server backups (documented manual backup only).
- Visit counting or click statistics for `/go/` links.
- Changes to the picture design.

## Risks
- **Shared links / SEO**: changing any existing `/go/<id>/` page or picture address would
  break cards already posted and cached by X/Facebook/LinkedIn. R1 and AC1 guard this.
- **Open redirect / misuse**: a weak target check would let anyone with the token (or a bug)
  send visitors elsewhere. Target is limited to the site's own pages (R7).
- **Token leak**: anyone with the token can add or delete posts. Mitigation: long token, only in
  the server env file and the task's secret settings, never logged; replacing it is a one-line
  change in `/etc/ar-cooling.env` plus restart.
- **Data loss**: server posts are no longer in git, and there is no automatic backup. A lost
  server would lose them (the links would 404). Disk use is small: about 0.5–1 MB per post,
  roughly 0.5–1 GB a year at 3 posts a day; the boot disk has plenty of room, but this should
  be watched.
- **`store.py import --replace`** deletes every content record today; if posts are put in the
  same table they would be wiped (R17).
- **1 GB server**: uploads must be size-limited before being read into memory (R8).
- **Task network access**: if `arcooling.in` is not in the cloud task's allowed list, Option A
  cannot work until it is added.
- **`posts.json` on `main` may already hold more posts than this copy**; the release must keep
  whatever is on `main` at that time.
- **`plan.json`** is also in git; if the task keeps updating it, it would still need commits
  (see open question 3).

## Open questions
1. **May we add `arcooling.in` to the posting task's allowed network list, and store the token
   in the task's secret/environment settings?** Default: yes, both; the token goes nowhere
   else (not in the task's written instructions).
2. **Which posts may be deleted, and by whom?** Default: server posts by the admin page and by
   the task's token; git posts stay read-only.
3. **What happens to `data/social/plan.json`?** Default: the task stops editing it and plans
   topics from the server's post list (R11) plus the site's pages; the file stays in git
   unchanged as history.
4. **Picture limits**: JPEG only, exact sizes 1200x630 and 1080x1080, 1 MB each. Default: yes
   (matches what the drawing tool makes today).
5. **Should posts already in git also be copied into the server storage?** Default: no; they
   keep being read from git so nothing about them changes.

## Owner decisions (2026-12-28)

1. Upload path: the posting task uploads directly over HTTPS to the token-protected API on arcooling.in. The owner will add arcooling.in to the allowed domains (claude.ai Settings > Capabilities). The token is kept in /etc/ar-cooling.env on the server and in the posting task only.
2. Backup: yes. Add a simple nightly copy of the social posts data and pictures on the server, keeping the last 7 days. It must stay light (no extra services beyond what the server already runs; a systemd timer or cron is fine).
3. Deleting: the admin page can delete server-stored posts; the task can delete a post it created (with its token). Posts that live in git are view-only in admin.
4. Analyst's defaults accepted for the rest: plan.json is no longer edited by the task (it plans from the server's post list); pictures JPEG only, exactly 1200x630 and 1080x1080, up to 1 MB each; posts already in git stay in git, unchanged.

## Decisions on the architect's questions (2026-12-28, coordinator, within the owner's decisions)

1. R18/AC13: the nightly social-posts backup timer the owner asked for is the one allowed exception; no other timer, service or background worker.
2. A deleted post id may not be reused (409), because social networks cache the old card.
3. The 3 MiB request limit may be set in Waitress for the whole site.
4. The nightly copy covers social posts only; content DB and enquiries keep their existing manual backup.
