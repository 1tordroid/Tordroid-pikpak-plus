# Tordroid Plus upgrade, November 2026

This upgrade brings in upstream PikPak Plus #196 to #214 (full-stack rewrite,
modular PikPakAPI, login cooldown and captcha fixes, multi-user task linking,
storage-full handling, maintenance page) on top of the Tordroid Plus branch,
plus the Tordroid fixes made while syncing (branch `sync-upstream-2026-11-28`).

Nothing here contains secrets. Values in angle brackets are placeholders.

## What changes for the family

- Everyone has to **sign in again once**: the web session moved from a token
  in the browser to an HttpOnly cookie. The Android app (TWA) is the same site,
  so it signs in again too.
- The app now lives at `/dashboard`. `/` is a small landing page that sends
  signed-in visitors on to the dashboard.
- If the server is down, pages show `/maintenance`; the homepage stays up with
  a notice.
- No database migration is needed. `pikpak-plus-server/tordroid_plus_setup.sql`
  already has every table and column the new code uses.

## Before you start

Paths assume the server layout from `deploy/setup-server.sh`
(`/opt/tordroid-plus`, with `docker-compose.prod.yml` saved there as
`docker-compose.yml`). Adjust if yours differs.

```bash
cd /opt/tordroid-plus
docker compose ps            # everything should be "running" / "healthy" now
```

## 1. Record what is running now (for rollback)

```bash
cd /opt/tordroid-plus
stamp=2026-11

# Keep the current deploy files
cp docker-compose.yml docker-compose.yml.bak-$stamp
cp .env .env.bak-$stamp
chmod 600 .env.bak-$stamp

# Write down the exact images that are running
for c in web server; do
  docker image inspect --format '{{index .RepoDigests 0}}' \
    ghcr.io/1tordroid/tordroid-plus-$c:latest
done | tee rollback-digests-$stamp.txt

# Keep them under a local tag as well, so a rollback does not need the registry
for c in web server; do
  docker tag ghcr.io/1tordroid/tordroid-plus-$c:latest \
    ghcr.io/1tordroid/tordroid-plus-$c:rollback-$stamp
done
```

## 2. Merge and let GitHub build the images

1. On GitHub, open a pull request from `sync-upstream-2026-11-28` into
   `tordroid-plus` and merge it. The branch is based on `tordroid-plus`, so it
   merges without conflicts. **Do not merge into `main`**: `main` follows
   upstream and still has upstream's `release.yml` workflow.
2. The push to `tordroid-plus` starts the **Docker images** workflow
   (`.github/workflows/docker-images.yml`). Wait until it is green: four build
   jobs (web/server × amd64/arm64), then the two manifest jobs that publish
   `:latest` and `:<commit sha>`.

   ```bash
   gh run list -R 1tordroid/Tordroid-pikpak-plus --workflow "Docker images" --limit 3
   gh run watch -R 1tordroid/Tordroid-pikpak-plus <run id>
   ```

   The server does not pull anything by itself; nothing changes until step 5.

## 3. Update the compose file on the server

The new compose file passes `FRONTEND_URL`, `COOKIE_SECURE` and the optional
SMTP settings to the server, worker and beat containers. Without it those
settings never reach the app.

```bash
cd /opt/tordroid-plus
curl -fsSL https://raw.githubusercontent.com/1tordroid/Tordroid-pikpak-plus/tordroid-plus/docker-compose.prod.yml \
  -o docker-compose.yml
diff -u docker-compose.yml.bak-2026-11 docker-compose.yml   # review the changes
```

## 4. Check and add settings in `.env`

Edit `/opt/tordroid-plus/.env` (keep it `chmod 600`).

- **`JWT_SECRET_KEY` must be at least 32 characters.** A shorter value is now
  ignored, and the server falls back to a secret stored inside its container,
  so every recreate would sign everyone out. Check the length:

  ```bash
  grep -E '^JWT_SECRET_KEY' .env | cut -d= -f2- | tr -d ' "' | awk '{print length}'
  ```

  If it prints less than 32 (or nothing), set a new one. Changing it signs
  everyone out, which happens with this upgrade anyway:

  ```bash
  openssl rand -hex 32     # 64 characters; paste it as JWT_SECRET_KEY=<value>
  ```

- **`FRONTEND_URL=https://plus.tordroid.com`**, with no trailing slash. It is
  used in password reset links and as the API's CORS origin; the default is
  `http://localhost:3000`.
- **`COOKIE_SECURE=true`**. This is the default in the new compose file; set it
  explicitly if you like. The site is only served over HTTPS (Caddy or the
  Cloudflare tunnel), and behind those the app cannot tell on its own that the
  request was HTTPS. Do not open the web container over plain `http://` from
  another machine: the browser would drop the sign-in cookie.
- Optional, for password reset e-mails: `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`,
  `SMTP_PASSWORD`, `SMTP_USE_TLS`, `SMTP_USE_SSL`, `SMTP_FROM_EMAIL`,
  `SMTP_FROM_NAME`. Without SMTP the reset link only appears in the server log,
  where an admin can pass it on.
- Unchanged: `user` / `passwd` (PikPak), `SUPABASE_URL`, `SUPABASE_KEY` (the
  secret key), `FAMILY_INVITE_CODE`, `ADMIN_EMAIL`, `ADMIN_PASSWORD`,
  `REDIS_URL` handling, the `COMPOSE_PROFILES` you use (`https` or `tunnel`).
  The invite code is the only thing between the internet and a new account, and
  the API has no rate limiting, so use a long random one (for example
  `openssl rand -base64 24`).

## 5. Pull and restart

```bash
cd /opt/tordroid-plus
docker compose pull
docker compose up -d
docker compose ps
```

`docker compose pull` fetches `:latest`, which is now the merged build. To pin
the exact build instead, put `IMAGE_TAG=<full commit sha of the merge>` in `.env`.

## 6. Health checks

```bash
cd /opt/tordroid-plus

# Containers up, server healthy
docker compose ps

# API through the web container (the same path the browser and the app use)
curl -fsS http://127.0.0.1:3000/api/health/live
curl -fsS http://127.0.0.1:3000/api/health/ready

# Web app answers
curl -fsS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:3000/login

# Public site
curl -fsS -o /dev/null -w '%{http_code}\n' https://plus.tordroid.com/
curl -fsS https://plus.tordroid.com/robots.txt        # must say Disallow: /
curl -fsS https://plus.tordroid.com/.well-known/assetlinks.json   # Android app link

# Errors since the restart
docker compose logs --since 15m server worker beat web | grep -iE 'error|traceback' | tail -n 50
```

Then in a browser:

1. Open https://plus.tordroid.com, sign in, and check that you land on
   `/dashboard`.
2. Downloads: the WebDAV logins are listed; `expiresAt` values now look like
   `2026-11-28T10:00:00Z`.
3. Open a finished download and press **Play video**; try **Open in VLC**.
4. Add a magnet that is already in your list: it says "Task already exists".
5. Admin: `/admin` loads for the admin account.
6. Sign up is refused without the invite code ("That family invite code is not
   correct").

## Rollback

There is no database migration, so a rollback only swaps the images and the
deploy files.

```bash
cd /opt/tordroid-plus
stamp=2026-11
cp docker-compose.yml.bak-$stamp docker-compose.yml
cp .env.bak-$stamp .env
IMAGE_TAG=rollback-$stamp docker compose up -d
docker compose ps
```

If the local `rollback-2026-11` tags are gone, pull the recorded digests and
tag them again:

```bash
while read -r ref; do
  docker pull "$ref"
  name="${ref%@*}"
  docker tag "$ref" "$name:rollback-$stamp"
done < rollback-digests-$stamp.txt
IMAGE_TAG=rollback-$stamp docker compose up -d
```

While rolled back, do not run `docker compose pull` (the `rollback-2026-11`
tag exists only on the server). To make the rollback permanent, revert the merge
on `tordroid-plus` on GitHub. That rebuilds `:latest` from the old code; then
remove `IMAGE_TAG` and run `docker compose pull && docker compose up -d`.

After a rollback everyone signs in again once more (the old version uses the
browser token, not the cookie). Data written by the new version (task records,
Redis caches) is read by the old version as before.
