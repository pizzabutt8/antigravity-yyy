# Lapemint Render-Free Cloud Automation

Render is **no longer required** for Lapemint scheduling, video rendering, or automatic YouTube uploads.

## Free-Tier Architecture (₹0, No Payment Method)
- **Frontend Dashboard:** Cloudflare Pages (`frontend/`, build command `npm run build`, output `dist`, env `VITE_API_BASE_URL=https://<worker>.workers.dev`).
- **Control-Plane API:** Cloudflare Workers (`cloudflare-worker/`, talks directly to Supabase REST API + dispatches GitHub Actions).
- **Database & Job Queue:** Supabase Free Postgres (`supabase/cloud_scheduler.sql` — already applied on `antigravity-yyy-connectors`: `cloud_schedule_config` seeded to `19:50` IST, `cloud_scheduled_jobs`, `cloud_job_runs`, `claim_due_cloud_jobs`).
- **Cloud Video Worker:** GitHub Actions (`.github/workflows/lapemint-cloud-worker.yml`, Ubuntu runner: 4 vCPU, 16 GB RAM, 14 GB SSD, full 1080×1920 @ 30fps FFmpeg rendering).
- **Large Gameplay Clip Storage (600 MB–1.2 GB × 10–20 clips):**
  - *Honest limit:* Supabase Free Storage is only **1 GB total** and Cloudflare R2 requires a payment method.
  - Use **Google Drive (15 GB free, no card required)** via the existing `backend/services/google_drive.py` integration for reusable gameplay clips (fits ~12–20 clips depending on size without re-uploading).

## Required GitHub Actions Secrets
Set in **Repo → Settings → Secrets and variables → Actions**:
- `SUPABASE_URL`
- `SUPABASE_SECRET_KEY`
- `CONNECTOR_ENCRYPTION_KEY` (must match the key used when YouTube OAuth tokens were encrypted)
- `PUBLIC_BASE_URL` (your Cloudflare Worker URL, e.g. `https://lapemint-cloud-api.<subdomain>.workers.dev`)
- Optional AI keys: `GEMINI_API_KEY`, `GROQ_API_KEY`, `CEREBRAS_API_KEY`, `OPENROUTER_API_KEY`

## Required Cloudflare Worker Secrets
Run inside `cloudflare-worker/` after `npx wrangler login`:
```powershell
npx wrangler secret put SUPABASE_URL
npx wrangler secret put SUPABASE_SECRET_KEY
npx wrangler secret put GITHUB_DISPATCH_TOKEN
npx wrangler secret put ADMIN_API_TOKEN   # optional
npx wrangler deploy
```

## Google Cloud Console OAuth Update
Add your Cloudflare Worker callback URI under **Authorized redirect URIs** (keep existing localhost URI for local use):
`https://<your-worker>.workers.dev/api/connectors/youtube/oauth/callback`
