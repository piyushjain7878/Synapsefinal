# Synapse — Deployment Runbook

A step-by-step guide to deploying Synapse to production. Target: **Railway**
(simplest — detects the Dockerfile, injects `$PORT`, has a Postgres add-on).
Render/Fly/Heroku work the same way with minor UI differences.

---

## 0. Before you push — ⚠️ git history exposure

`users.db` (real emails + bcrypt password hashes) is still in **git history**,
even though it's now untracked. Your remote is public-capable
(`github.com/piyushjain7878/Synapsefinal`).

**If that repo is or will be public, purge history before pushing:**

```bash
pip install git-filter-repo
git filter-repo --invert-paths \
  --path users.db --path chat_history.json --path progress_db.json \
  --path data/chat_history_f635f833-1e08-4941-8fb6-dad7aa5af777.json \
  --path data/progress_f635f833-1e08-4941-8fb6-dad7aa5af777.json
git remote add origin https://github.com/piyushjain7878/Synapsefinal.git   # re-add (filter-repo drops it)
git push --force origin main
```

This rewrites history and force-pushes. If the repo is **private and stays
private**, you can skip this and do it later — but rotate any exposed passwords.

---

## 1. Commit the work

```bash
git add -A
git commit -m "Production hardening: Postgres, storage, security, deploy config"
git push origin main
```

---

## 2. Provision Postgres (Neon — free tier)

1. Sign up at [neon.tech](https://neon.tech) → **New Project**.
2. Copy the **connection string** (looks like
   `postgresql://user:pass@ep-xxx.us-east-2.aws.neon.tech/neondb?sslmode=require`).
3. Keep the `?sslmode=require` suffix — psycopg needs it.

Tables are created automatically on first boot (`init_db()` runs at startup).

---

## 3. Deploy on Railway

1. Sign up at [railway.app](https://railway.app) → **New Project** →
   **Deploy from GitHub repo** → pick `Synapsefinal`.
2. Railway detects the `Dockerfile` and builds it. `$PORT` is injected
   automatically (the Dockerfile CMD already expands it).
3. Go to the service → **Variables** → add the env vars in step 4.
4. Railway gives you a URL like `https://synapse-production.up.railway.app`.

---

## 4. Set environment variables (on Railway → Variables)

**Required:**

| Variable | Value |
|---|---|
| `AUTH_SECRET_KEY` | the 64-char key from your local `.env` (or generate a new one) |
| `GROQ_API_KEY` | `gsk_...` from [console.groq.com](https://console.groq.com) |
| `ENVIRONMENT` | `production` |
| `DATABASE_URL` | your Neon connection string from step 2 |
| `ALLOWED_ORIGINS` | your Railway URL, e.g. `https://synapse-production.up.railway.app` |

> The Dockerfile already sets `ENVIRONMENT=production`, but setting it explicitly
> in Railway is clearer. Note: with `ENVIRONMENT=production`, the app **refuses to
> boot without `AUTH_SECRET_KEY`** — that's intentional.

**Optional (add later):**

| Variable | Purpose |
|---|---|
| `STORAGE_BACKEND=s3` + `S3_BUCKET` + `AWS_*` | persist uploaded files (else they're ephemeral) |
| `REDIS_URL` | distributed rate limiting (needed for >1 instance) |
| `QUEUE_BACKEND=rq` + a `worker` service running `python worker.py` | offload indexing |
| `SENTRY_DSN` | error monitoring |

---

## 5. Verify the deploy

```bash
curl https://YOUR-URL/health      # → {"status":"ok"}
curl https://YOUR-URL/ready       # → {"status":"ready","database":"postgres"}
```

Then open `https://YOUR-URL` → register an account → upload a PDF → chat.

- `/ready` returning `"database":"postgres"` confirms it's on Neon, not SQLite.
- If AI responses say *"Demo Mode"*, your `GROQ_API_KEY` isn't set correctly.

---

## 6. Custom domain (optional)

Railway → service → **Settings → Networking → Custom Domain**. Add your domain,
create the CNAME it shows, then add the domain to `ALLOWED_ORIGINS`.

---

## Known limitations at this stage (be aware)

- **Uploaded files are ephemeral** until you set `STORAGE_BACKEND=s3` — they're
  lost on redeploy. Fine for a demo; fix before real users rely on documents.
- **Rate limiting is per-instance** until `REDIS_URL` is set. Fine on 1 instance.
- **No automated tests / CI yet** (Phase 5) — iterate carefully.
- **Retrieval is keyword-based** (FTS5/tsvector), not semantic (Phase 3).

These are documented tradeoffs, not blockers for a private beta.
