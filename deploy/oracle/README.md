# Running the website on Oracle Cloud (Always Free)

This puts the whole website (public pages and the `/admin` editor) on a free Oracle Cloud
server, at your own domain with HTTPS. Until step 6, arcooling.in keeps running on GitHub
Pages exactly as now, so nothing breaks while you set this up.

**What it costs:** ₹0 on the Always Free tier. Oracle asks for a card to verify your
identity; Always Free resources are not charged. Stay on Always Free shapes (below) and
don't upgrade the account to "Pay As You Go" unless you mean to.

## 0. Test it on your PC first

```
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python serve.py        # open http://127.0.0.1:8080
```

This is the same server program (Waitress) the Oracle server runs. It uses your `.env`
and your local database (`instance/ar_cooling.db`). Press Ctrl+C to stop it.

## 1. Create the Oracle Cloud account

1. Go to https://www.oracle.com/cloud/free/ and click **Start for free**.
2. **Home region:** pick **India South (Hyderabad)**, the closest to your customers.
   It can't be changed later. If Hyderabad has no free capacity, Mumbai is fine.
3. Verify your email, phone and card. Wait for the "account is ready" email.

## 2. Create the server

1. In the console: **☰ Menu → Compute → Instances → Create instance**.
2. **Name:** `ar-cooling`.
3. **Image and shape → Edit:**
   - Image: **Canonical Ubuntu 24.04**.
   - Shape: **Ampere → VM.Standard.A1.Flex**, 1 OCPU and 6 GB memory (Always Free).
     If it says "out of capacity", try again later, or use **VM.Standard.E2.1.Micro**
     (also Always Free; smaller but enough for this site).
4. **Networking:** keep "Create new virtual cloud network" and **Assign a public IPv4 address**.
5. **Add SSH keys:** choose **Generate a key pair for me** and click **Save private key**.
   Keep this file safe: it is the only way into the server.
6. Click **Create**. When it shows **Running**, copy its **Public IP address**.

## 3. Open the web ports in Oracle's network

1. On the instance page, click the **subnet** link, then the **Default Security List**.
2. **Add Ingress Rules**, twice:
   - Source CIDR `0.0.0.0/0`, IP protocol TCP, destination port `80`
   - Source CIDR `0.0.0.0/0`, IP protocol TCP, destination port `443`

## 4. Connect to the server

From PowerShell on your PC (use the key file you saved and the server's IP):

```
ssh -i C:\path\to\ssh-key.key ubuntu@<server IP>
```

Type `yes` the first time. If it says the key's permissions are too open, run
`icacls C:\path\to\ssh-key.key /inheritance:r /grant:r "$($env:USERNAME):R"` and try again.

## 5. Install the website

On the server (the second argument is the git branch; use `main` once this is merged):

```
curl -fsSL https://raw.githubusercontent.com/AbdulRaheem-Sheik/ar-cooling-solutions/feature/oracle-cloud/deploy/oracle/setup.sh -o setup.sh
sudo bash setup.sh arcooling.in feature/oracle-cloud
```

It takes a few minutes and ends with **"Done. The website is running."** Open
`http://<server IP>` in your browser: you should see the site.

Turn on the admin login:

```
sudo nano /etc/ar-cooling.env        # fill in AR_ADMIN_USERNAME and AR_ADMIN_PASSWORD (12+ characters)
sudo systemctl restart ar-cooling
```

(In nano: Ctrl+O, Enter to save; Ctrl+X to exit.)

## 6. Point arcooling.in at the server (go live)

Only do this once step 5 works. At your domain registrar's DNS settings:

- Change the **A** record for `arcooling.in` (`@`) to the server's IP. Remove the old
  GitHub Pages A records (185.199.108–111.153).
- Change `www` to an **A** record with the same IP (or a CNAME to `arcooling.in`).

Within minutes to a few hours, https://arcooling.in loads from your server; Caddy gets
the HTTPS certificate by itself. Then in GitHub, **Settings → Pages**, unpublish the
site (or keep it as a fallback until you're confident).

## Day to day

| Task | Command (on the server) |
|---|---|
| Deploy new code from GitHub | Automatic: the server checks `main` every 5 minutes and updates itself |
| Deploy right now | `sudo systemctl start ar-cooling-update` |
| See recent automatic updates | `sudo journalctl -u ar-cooling-update -n 20` |
| Apply changes to the server setup (Caddyfile, service files) | `sudo bash /opt/ar-cooling/deploy/oracle/setup.sh arcooling.in main` |
| See the app's logs | `sudo journalctl -u ar-cooling -f` |
| Restart the app | `sudo systemctl restart ar-cooling` |
| Back up all server data to your PC | see "Copy everything to your PC" under Social posts below (one copy of `/var/lib/ar-cooling/` holds the content database, enquiries and social posts; enquiries are customers' details, so keep it private) |

Admin edits live in the server's database (`/var/lib/ar-cooling/ar_cooling.db`), which
updates never touch. Changes you push to `data/` in git only reach a database that is
empty; to load them over existing content, run on the server:
```
sudo -u arcooling AR_DATABASE_PATH=/var/lib/ar-cooling/ar_cooling.db /opt/ar-cooling/.venv/bin/python /opt/ar-cooling/store.py import --replace
```

This discards admin edits made on the server, so back up the database first.

## Enquiries

Every enquiry from the website is saved in `/var/lib/ar-cooling/enquiries.db` *before* it is
emailed, then emailed to the team for its type. If an email fails, the enquiry is still saved:

- **See all enquiries, and any whose email failed:** log in at `https://arcooling.in/admin` →
  **Open enquiries**. Failed ones are marked in red with the error; press **Send again**, or
  **Send all waiting emails again**, once the problem is fixed.
- **On the server:** `sudo journalctl -u ar-cooling | grep Enquiry` shows "saved" and "notified"
  or "FAILED" lines (references and teams only, never customer details).
- **Retry from the command line:**
  `sudo -u arcooling bash -c 'set -a; . /etc/ar-cooling.env; /opt/ar-cooling/.venv/bin/python /opt/ar-cooling/enquiries.py retry'`

Settings in `/etc/ar-cooling.env` (then `sudo systemctl restart ar-cooling`):

| Setting | Meaning |
|---|---|
| `AR_NOTIFY_BACKEND` | `formsubmit` (default), `smtp`, or `log` (save only, no email) |
| `AR_ENQUIRY_INBOX_GENERAL` | Fallback inbox for every team (default `enquiry@arcooling.in`) |
| `AR_ENQUIRY_INBOX_PARTS`, `_SERVICE`, `_COMMERCIAL` | Each team's own inbox; empty = the general one |
| `AR_SMTP_HOST`, `_PORT`, `_USER`, `_PASSWORD`, `_FROM` | Only for `smtp` (e.g. a Zoho mailbox and app password) |
| `AR_ENQUIRIES_DB_PATH` | Where enquiries are saved; default `enquiries.db` next to `AR_DATABASE_PATH` |

With FormSubmit, the first email to a new inbox asks that inbox to click **Activate**; until
then those enquiries show as failed in the admin (still saved) and can be sent again after.
To back up enquiries (the file holds customers' details: keep every copy private), on the
server run `sudo install -m 600 -o ubuntu /var/lib/ar-cooling/enquiries.db ~/enquiries-backup.db`,
then from PowerShell `scp -i <key> ubuntu@<IP>:enquiries-backup.db .`, then delete the server copy.

## Social posts

New social posts are no longer added to `data/social/posts.json` in git. The daily posting
task draws each post's two pictures and sends the post straight to the website over HTTPS
(`POST /api/social/posts`), which publishes it at `https://arcooling.in/go/<id>/` within
seconds. No pull request, no merge. The older posts in `posts.json` stay exactly where they
are and keep working at the same addresses.

### Turn it on (once)

1. Make a token on the server:
   `python3 -c "import secrets; print(secrets.token_urlsafe(32))"` (a 43-character secret).
2. `sudo nano /etc/ar-cooling.env` and add a line `AR_SOCIAL_API_TOKEN=<the token>`.
3. `sudo bash /opt/ar-cooling/deploy/oracle/setup.sh arcooling.in main`. This restarts the
   website (so it reads the token) and turns on the nightly backup below.
   (`sudo systemctl restart ar-cooling` alone also turns on the API, but not the backup.)
4. In claude.ai, **Settings → Capabilities**, add `arcooling.in` to the posting task's allowed
   domains, and put the same token in the task's secret / environment settings as
   `AR_SOCIAL_API_TOKEN`. Never paste it into the task's written instructions, a file in git,
   or a chat.

Until the token is set (or if it is shorter than 32 characters), the API refuses every request
and the rest of the site works as normal. Ten wrong tokens from one address in 15 minutes
block that address for 15 minutes.

The task always talks to `https://arcooling.in` (the default). The sending tool refuses a
plain `http://` address (except `127.0.0.1` / `localhost` for testing on your own PC), so the
token is never sent unencrypted, and it does not follow redirects: if `AR_SOCIAL_API_URL` is
set to e.g. `https://www.arcooling.in`, it stops with a message instead of sending the token on.

**To replace the token** (e.g. if it may have leaked): make a new one, change the line in
`/etc/ar-cooling.env`, `sudo systemctl restart ar-cooling`, and update the task's setting.

### How the posting task uses it

```
python tools/make_social_posts.py --post post.json --out /tmp/social --send   # draw and publish
python tools/make_social_posts.py --list                                       # ids and topics on the site
python tools/make_social_posts.py --delete 2026-12-29-1                        # remove a post sent by mistake
```

The task posts the `share_url` that comes back. It no longer edits `posts.json` or
`plan.json`; it plans topics from `--list`. An id is used once only: a repeat (or an id of a
deleted post) is refused with 409, because X, Facebook and LinkedIn keep the old card for an
address they have already seen.

### Checking and removing posts

Log in at `https://arcooling.in/admin` → **Open social posts**. Every post is listed, newest
first, marked **Server** (sent by the task; can be deleted) or **Git** (older; view-only).
A post's page shows both pictures, with **Open / save for Instagram** for the square one, and
the caption and hashtags ready to copy. Deleting asks you to confirm, because links already
shared for that post stop working.

On the server, `sudo journalctl -u ar-cooling | grep "Social post"` shows "created" and
"deleted" lines (ids only; the token is never logged).
`sudo journalctl -u ar-cooling | grep "wrong token"` shows refused attempts with the address
and time only (never what was sent). A few in a row from one address means someone is guessing;
if they come from the posting task, its token setting is out of date.

### Where they are kept

| What | Where |
|---|---|
| Post text | `/var/lib/ar-cooling/social/posts.db` |
| Share cards (1200x630) | `/var/lib/ar-cooling/social/card/<id>.jpg`, public at `https://arcooling.in/media/social/<id>.jpg` |
| Square pictures (1080x1080) | `/var/lib/ar-cooling/social/square/<id>.jpg`, public at `https://arcooling.in/media/social/square/<id>.jpg` |

Updates from GitHub and `store.py import --replace` never touch this folder. Each post takes
about 0.5 MB, roughly 0.5 GB a year at 3 posts a day. Check disk use now and then with
`du -sh /var/lib/ar-cooling` and `df -h /`.

### Nightly backup

Every night at about 02:30 (India time) the server copies the social posts and pictures to
`/var/backups/ar-cooling/social/<date>/` and keeps the last 7 days. The pictures are
hard-linked, so the copies use almost no extra space.

- See when it last ran and will run next: `systemctl list-timers ar-cooling-backup.timer`
- See its result: `sudo journalctl -u ar-cooling-backup -n 5` ("Backed up N posts to ...")
- Run it now: `sudo systemctl start ar-cooling-backup`

This copy is on the same disk as the website. It protects against mistakes (a wrong delete),
**not** against losing the server. Keep an off-server copy too (below).

**To restore a deleted post or everything from a night's copy:**

The backup folder is private to the website's user, so every command below needs `sudo` and
full paths (a plain `cd` into it fails with "Permission denied").

1. See which nights are kept. Each folder is named after the India date of the night it was
   made, e.g. `2027-01-05`:
   ```
   sudo ls /var/backups/ar-cooling/social
   ```
2. Copy the current posts aside first, so you can go back if the restore was a mistake
   (if that folder already exists from an earlier restore, remove or rename it first):
   ```
   sudo cp -a /var/lib/ar-cooling/social /var/lib/ar-cooling/social-before-restore
   ```
3. Restore, replacing `2027-01-05` with the date you picked in step 1 (three places):
   ```
   sudo systemctl stop ar-cooling
   sudo cp -a --update=none /var/backups/ar-cooling/social/2027-01-05/card /var/backups/ar-cooling/social/2027-01-05/square /var/lib/ar-cooling/social/
   sudo rm -f /var/lib/ar-cooling/social/posts.db-wal /var/lib/ar-cooling/social/posts.db-shm
   sudo cp /var/backups/ar-cooling/social/2027-01-05/posts.db /var/lib/ar-cooling/social/posts.db
   sudo chown -R arcooling:arcooling /var/lib/ar-cooling/social
   sudo systemctl start ar-cooling
   ```
   The `cp -a --update=none` line adds back missing pictures only (the ones still there are
   the same files).

Posts sent after that night are lost by this restore (their pictures stay on disk unused);
they are still in `/var/lib/ar-cooling/social-before-restore` from step 2. When everything
works, remove that folder: `sudo rm -r /var/lib/ar-cooling/social-before-restore`.

### Copy everything to your PC (off-server backup)

One copy of `/var/lib/ar-cooling/` covers the content database, the enquiries and the social
posts. It contains customers' enquiry details: keep every copy private and delete the
temporary one on the server afterwards. On the server:
```
sudo tar -czf ~/ar-cooling-backup.tgz -C /var/lib ar-cooling && sudo chown ubuntu ~/ar-cooling-backup.tgz && chmod 600 ~/ar-cooling-backup.tgz
```
then from PowerShell on your PC `scp -i <key> ubuntu@<IP>:ar-cooling-backup.tgz .`, then on
the server `rm ~/ar-cooling-backup.tgz`.
