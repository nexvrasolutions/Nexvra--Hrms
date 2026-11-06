# Deployment: Vercel frontend + separate backend server

This is the split variant of [deployment.md](deployment.md). The Next.js frontend runs on Vercel. The Django API, PostgreSQL 16 and the private files run on one Ubuntu server, for example Oracle Cloud Always Free.

```
Browser ──HTTPS──► Vercel (Next.js, project "Nexvra--Hrms")
                     ├─ pages
                     ├─ /api/*            route handler src/app/api/[...path]/route.ts ──┐
                     └─ /api/* multipart  Vercel edge rewrite (uploads > 4.5 MB) ────────┤
                                                                                         ▼
                              HTTPS  nginx :443 (backend domain) ──► gunicorn 127.0.0.1:8000 ──► PostgreSQL 16 (localhost)
                                     systemd: nexvra-backend, nexvra-reconcile.timer (2 min), nexvra-backup.timer (02:30)
```

The browser only ever talks to the Vercel domain. Vercel forwards `/api/*` to the backend server-side. So:

- the session and CSRF cookies are first-party cookies on the Vercel domain;
- no CORS is needed;
- the backend address is never sent to the browser.

**Why uploads use a separate path:** a Vercel Function accepts at most 4.5 MB of request body, but a document or message attachment may be up to 10 MB. On Vercel only, `next.config.ts` routes `multipart/form-data` requests through a Vercel edge rewrite instead. The rewrite sends them to the same backend with the same cookies and CSRF header. Downloads are not affected, because the route handler streams responses.

## Values you must provide

| Value | Used for |
|---|---|
| Backend domain, e.g. `api.your-company.com` (or a free DuckDNS name) with an A record pointing to the server IP | `BACKEND_DOMAIN`; certificate; `DJANGO_ALLOWED_HOSTS`; Vercel `BACKEND_URL`. Only Vercel resolves this name, so an ISP that blocks `duckdns.org` (some Indian ISPs do) does not affect users. It only affects admins testing from that network: use `curl --resolve <domain>:443:<server-ip>` or DNS 1.1.1.1. |
| Vercel production URL, e.g. `https://nexvra-hrms.vercel.app`, plus any custom domain | `FRONTEND_ORIGINS` → `DJANGO_CSRF_TRUSTED_ORIGINS`, `FRONTEND_URL` |
| E-mail address for Let's Encrypt | `LETSENCRYPT_EMAIL` |
| SMTP host, user and password (optional) | `EMAIL_*` in `/etc/nexvra-hrms/backend.env` |

## 1. Back up the existing data first

Never start production on an empty database. Make a verified backup set from the system that holds the data you keep, before anything else.

**From an existing server or PC running the app:** run `manage.py backup_hrms` there ([backup.md](backup.md)). The result is the `nexvra-backup-<time>` folder that step 2 restores. Test-restore it into a scratch database first.

**From the old Railway deployment** (only if its data is kept): the services are `Postgres` and `Nexvra--Hrms`, with the volume `nexvra-private-media` mounted at `/data`. The Railway services must be running for this step. Run these on the admin PC, in Git Bash, from the repository root:

```bash
mkdir -p backups/railway-export && cd backups/railway-export     # backups/ is gitignored
# Database: custom-format dump made inside the Railway Postgres container, streamed as base64.
railway ssh --service Postgres -- "pg_dump -U postgres -d railway -Fc --no-owner --no-acl | base64 -w0" > db.b64
base64 -d db.b64 > railway.dump && rm db.b64
# Private files (documents, photos, message attachments):
railway ssh --service Nexvra--Hrms -- "tar -C /data/private_media -czf - . | base64 -w0" > media.b64
base64 -d media.b64 > media.tgz && rm media.b64
```

Then convert the export into a standard verified set using the app's own tools (`backup_hrms`):

1. Restore `railway.dump` into a scratch database: `createdb nexvra_railway_snapshot`, then `pg_restore --no-owner --no-acl -d nexvra_railway_snapshot railway.dump`.
2. Extract `media.tgz` into a scratch folder.
3. Run `manage.py backup_hrms` with `DATABASE_URL` set to the scratch database, `PRIVATE_MEDIA_ROOT` set to the scratch folder, and `BACKUP_DIR` set to `backups/`.
4. Test-restore that set into another scratch database with `restore_hrms --database ... --media-target ...` ([backup.md](backup.md)), and compare the row counts.

If Railway's PostgreSQL is newer than 16, `pg_restore` 16 cannot read its custom-format dump. In that case dump as plain SQL instead (`-Fp`) and load it with `psql`.

## 2. Backend server

On a fresh Ubuntu 22.04/24.04 server (Oracle Cloud: also allow TCP 80 and 443 in the VCN security list):

```bash
git clone https://github.com/vishak239/Nexvra--Hrms.git /tmp/nexvra && cd /tmp/nexvra
sudo BACKEND_DOMAIN=<api.your-domain> FRONTEND_ORIGINS=https://<vercel-domain> \
     LETSENCRYPT_EMAIL=<you@your-domain> bash deploy/ubuntu/setup-backend.sh
```

[`deploy/ubuntu/setup-backend.sh`](../deploy/ubuntu/setup-backend.sh) takes these steps, and is safe to re-run:

1. It installs PostgreSQL 16 (localhost only), nginx, Python and certbot.
2. It opens only ports 22, 80 and 443. This includes Oracle's default iptables rules.
3. It creates the `nexvra` user and the private folders.
4. It generates the database password and `DJANGO_SECRET_KEY` on the server, into `/etc/nexvra-hrms/backend.env` (mode 640).
5. It runs `migrate` and `check --deploy`.
6. It enables `nexvra-backend`, `nexvra-reconcile.timer` and `nexvra-backup.timer`.
7. It gets a Let's Encrypt certificate (auto-renewing) and installs [`deploy/nginx/nexvra-hrms-api.conf.template`](../deploy/nginx/nexvra-hrms-api.conf.template).

Then load the data from step 1:

```bash
scp -r backups/nexvra-backup-<time> ubuntu@<server>:/tmp/      # from the admin PC
sudo mv /tmp/nexvra-backup-<time> /var/backups/nexvra-hrms/ && sudo chown -R nexvra:nexvra /var/backups/nexvra-hrms
sudo systemctl stop nexvra-backend
sudo -u nexvra bash -c 'set -a; . /etc/nexvra-hrms/backend.env; set +a; cd /opt/nexvra-hrms/backend; .venv/bin/python manage.py restore_hrms /var/backups/nexvra-hrms/nexvra-backup-<time> --yes && .venv/bin/python manage.py migrate'
sudo systemctl start nexvra-backend
sudo systemctl start nexvra-backup && sudo tail -1 /var/backups/nexvra-hrms/backup.log     # must say OK
```

## 3. Vercel project

| Setting | Value |
|---|---|
| Project name | `Nexvra--Hrms` (a new project; do not touch other projects) |
| Repository / root directory | `vishak239/Nexvra--Hrms` / `frontend` |
| Framework / install / build | Next.js / `npm ci` / `npm run build` (also set in [`frontend/vercel.json`](../frontend/vercel.json)) |
| Function region | `bom1` Mumbai (in `vercel.json`); move it next to the backend if that is elsewhere |
| Environment variable | `BACKEND_URL=https://<api.your-domain>` (Production; also Preview if previews should work) |

`BACKEND_URL` is read when the app is built, because the upload rewrite is created then, and again at runtime. After changing it, **redeploy**.

Add every Vercel domain that users will open to `DJANGO_CSRF_TRUSTED_ORIGINS` on the server, then run `sudo systemctl restart nexvra-backend`. Otherwise sign-in fails the CSRF check.

## 4. Verify, then cut over

- [ ] `https://<api-domain>/api/health/` → `{"status":"ok","database":"ok"}`
- [ ] Vercel URL: the home and login pages load; sign-in works, the session survives a reload, and sign-out works
- [ ] Each role sees only its own menus and data; employees, attendance, leave and payroll screens load
- [ ] Upload a file larger than 5 MB (a document, or a message attachment), then download it as an authorised user. Another employee gets 403
- [ ] Notifications and messages arrive
- [ ] `systemctl list-timers 'nexvra-*'` shows both timers; `journalctl -u nexvra-reconcile` shows runs
- [ ] Backup log says `OK`, and a test restore has been done
- [ ] `/private_media/...` and `/.env` return 404; port 5432 is closed from outside (`nc -vz <ip> 5432`)
- [ ] Record counts (employees, attendance records, leave requests, payslips, documents) match the old system

Only after all of the above, and with the owner's approval, retire the old Railway services.
