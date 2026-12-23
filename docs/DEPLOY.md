# Hosting it on a cheap server with your own domain

The app runs on your computer first. When you want both of you to reach it from anywhere, this puts it on
a small server with HTTPS. Every page is behind login, and the database and `.env` never leave the server.

> The Docker files were written but not built on the development machine (Docker was not running). Run
> `docker compose build` once on your own computer before paying for a server.

## What you need

- A small Linux server: 1 vCPU and 1 GB of memory is enough. Hetzner, DigitalOcean, Vultr and Linode all
  have one for about $5 to $7 a month.
- A domain or subdomain, for example `deals.yourdomain.com`.
- The code in a **private** GitHub repository.

## Steps

1. **Point the domain at the server.** In your DNS settings add an `A` record for `deals` with the
   server's IP address.

2. **Install Docker on the server.**

   ```bash
   ssh root@YOUR_SERVER_IP
   curl -fsSL https://get.docker.com | sh
   ```

3. **Get the code.**

   ```bash
   git clone https://github.com/YOUR_NAME/amazon-arbitrage.git
   cd amazon-arbitrage
   ```

4. **Create `.env` on the server.** Never commit this file; type it on the server.

   ```bash
   cp .env.example .env
   nano .env
   ```

   Set at least:

   ```
   DOMAIN=deals.yourdomain.com
   SESSION_SECRET=<run: openssl rand -base64 48>
   USER1_NAME=ali
   USER1_PASSWORD=<a long password>
   USER2_NAME=partner
   USER2_PASSWORD=<a different long password>
   KEEPA_API_KEY=<your key>
   ```

   Then `chmod 600 .env`.

5. **Start it.**

   ```bash
   mkdir -p data && sudo chown -R 1000:1000 data config
   docker compose up -d --build
   ```

   Caddy gets an HTTPS certificate on its own within a minute. Open `https://deals.yourdomain.com`.
   The compose file sets `HTTPS_ONLY=true`, so the login cookie is only ever sent over HTTPS.

6. **Change both passwords** under Settings, then remove the two `USERn_PASSWORD` lines from `.env`.
   Accounts already in the database are not touched by `.env` afterwards.

7. **Firewall.** Leave only ports 22, 80 and 443 open (`ufw allow 22,80,443/tcp && ufw enable`).

## Moving your existing data

Copy the `data/` folder (it holds `arb.db`, uploaded price lists and reports) and any mappings you saved
in `config/mappings/` to the server before step 5:

```bash
scp -r data config/mappings root@YOUR_SERVER_IP:amazon-arbitrage/
```

## Updating

```bash
cd amazon-arbitrage
git pull
docker compose up -d --build
```

## Backups

Everything worth keeping is in `data/arb.db` and `config/`. A nightly copy is enough:

```
30 3 * * * cp /root/amazon-arbitrage/data/arb.db /root/backups/arb-$(date +\%F).db
```

## Automatic runs on the server

The dashboard container looks for deals by itself every 60 minutes (Settings > Automatic runs), so no cron
job is needed. Run only one app container: two would each run the schedule (a lock file stops them running
at the same moment, but every run would be done twice). For a server without the dashboard, run
`python -m arb watch` instead.

The nightly database copy above (with `sqlite3 data/arb.db ".backup ..."` if you want it consistent while a
run is writing) is still worth keeping.

## What protects it

- Every page and action requires login; passwords are stored as scrypt hashes.
- Five wrong passwords lock that name for five minutes.
- Forms carry a CSRF token; cookies are HttpOnly, SameSite=Lax and, when hosted, Secure.
- Pages send `Content-Security-Policy`, `X-Frame-Options: DENY` and `no-store` headers.
- There are no open API docs and no public endpoints except `/login` and `/healthz`.
- `.env`, the database and uploads are in `.gitignore` and `.dockerignore`.

It is a two-person tool, not a hardened public service. Keep the server updated
(`apt update && apt upgrade`) and use long, unique passwords.

## Without Docker

```bash
./setup.sh
HTTPS_ONLY=true ./run serve --host 127.0.0.1 --port 8000
```

and put Caddy or nginx in front of port 8000 for HTTPS.
