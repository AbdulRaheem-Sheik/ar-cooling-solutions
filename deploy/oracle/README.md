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
| Back up the database to your PC | from PowerShell: `scp -i <key> ubuntu@<IP>:/var/lib/ar-cooling/ar_cooling.db .` |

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
