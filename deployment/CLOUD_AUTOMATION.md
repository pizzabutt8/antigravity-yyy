# Lapemint Autonomous Cloud Automation — Deployment, Hosting & Recovery Guide

## Architecture Overview (₹0, No Credit Card Required)

- **Web Control Plane (UI + API):** Render Free (`https://antigravity-yyy-1.onrender.com`, service `srv-dci3f3q9lscs73f0qsrg`). May sleep after 15 minutes of inactivity — that is expected and does **not** stop scheduled cloud uploads.
- **Centralized Persistent Database & Queue:** Supabase Free PostgreSQL (`supabase/connectors.sql` + `supabase/cloud_scheduler.sql`). Stores encrypted connector tokens, recurring daily config (`cloud_schedule_config`), scheduled jobs (`cloud_scheduled_jobs`), atomic `SKIP LOCKED` claims (`claim_due_cloud_jobs`), and execution history (`cloud_job_runs`).
- **Independent Cloud Worker:** GitHub Actions cron workflow (`.github/workflows/lapemint-cloud-worker.yml`) running every 10 minutes on `ubuntu-latest`. Because `pizzabutt8/antigravity-yyy` is a public repository, GitHub-hosted runners provide **₹0, no credit card, unlimited minutes, 4 vCPU, 16 GB RAM, 14 GB SSD** — eliminating Render Free's 512 MB OOM limits for FFmpeg and running even when your laptop is switched off.
- **Media Storage Split (Important Free-Tier Limit):**
  - **Image Packs & Rendered Upload Staging:** Supabase Storage (`studio-state` bucket, incremental per-file uploads, 16 MB chunks for large files). **Supabase Free Storage cap is 1 GB total.**
  - **Large Parkour Background Library (600 MB–1.2 GB × 10–20 videos = 6–24 GB):** Exceeds Supabase Free's 1 GB cap and Render Free's 512 MB RAM / ephemeral disk. `backend/services/google_drive.py` remains in the codebase (15 GB free on Google Drive) and `video_editor.py` now supports pulling a single active Drive clip to temporary disk on GitHub Actions runners (`GITHUB_ACTIONS=true`) and deleting it after rendering.

## Why CoalByte Was Not Selected as Primary Scheduler

- CoalByte's free tier offers 1 GB RAM / 1 vCPU / 8 GB NVMe with no credit card and disabled idle sleep, **but** requires manual dashboard renewal every 5 days (with permanent deletion 48 hours after a missed renewal) and still only gives 8 GB disk (insufficient for 10–20 × 0.6–1.2 GB videos).
- GitHub Actions + Supabase Postgres requires **no 5-day manual renewal**, no credit card, and gives 4 vCPU / 16 GB RAM / 14 GB SSD per worker run.

## Known Free-Tier Restrictions (Honest Limitations)

1. **GitHub Actions cron jitter:** `schedule: '*/10 * * * *'` can be delayed by 5–15+ minutes during peak UTC hours. Jobs run strictly after `scheduled_for <= now()` in `Asia/Kolkata`, never early.
2. **GitHub 60-day inactivity rule:** Scheduled workflows on public repos pause if there are zero commits for 60 days (re-enable with one click in the Actions tab or push a commit).
3. **Supabase 7-day inactivity pause:** Free projects pause after 7 days with no database traffic. Active daily/scheduled worker runs keep it awake automatically.
4. **Render URL mismatch:** This repo's active Render service is `https://antigravity-yyy-1.onrender.com` (`srv-dci3f3q9lscs73f0qsrg`), not `antigravity-yyy.onrender.com`.
5. **YouTube OAuth Testing Mode:** If your Google Cloud OAuth consent screen is in "Testing" mode, refresh tokens expire every 7 days. Publish the app to "In production" (no card required for personal/test use) or reconnect weekly.
6. **YouTube Data API Quota:** Default free quota allows ~6 video uploads/day (1,600 units/upload out of 10,000 daily units).

## One-Time Setup Steps to Activate Cloud Execution

1. **Run SQL Schema in Supabase:**
   - Open your Supabase Dashboard → **SQL Editor**.
   - Paste and run `supabase/cloud_scheduler.sql`.
   - Confirm `cloud_schedule_config`, `cloud_scheduled_jobs`, `cloud_job_runs`, and `claim_due_cloud_jobs` exist.
2. **Add GitHub Actions Secrets (`Settings → Secrets and variables → Actions`):**
   - `SUPABASE_URL` (same as Render)
   - `SUPABASE_SECRET_KEY` (same as Render)
   - `CONNECTOR_ENCRYPTION_KEY` (exact same Fernet key as Render — do NOT rotate or stored tokens become unreadable)
   - `PUBLIC_BASE_URL` = `https://antigravity-yyy-1.onrender.com`
   - Optional AI keys: `GEMINI_API_KEY`, `GROQ_API_KEY`, `CEREBRAS_API_KEY`, `OPENROUTER_API_KEY`
3. **Verify Workflow:**
   - Open GitHub → **Actions → Lapemint Cloud Scheduler Worker → Run workflow** (`dry_run: true`).
   - Confirm green check and `[cloud_worker] dry-run complete`.
4. **Manage Scheduled Uploads in UI:**
   - Open Lapemint → **Daily Auto** tab.
   - Verify badge reads **`Supabase Cloud Queue`** (not `Local SQLite Queue`).
   - Either enable **Daily Autonomous Schedule** (`Asia/Kolkata`) or pick an already-rendered Gallery Short under **Cloud Scheduled Uploads Queue**, choose date/time (IST), privacy, check **Explicitly allow automatic cloud upload**, and click **Schedule Cloud Upload**.

## Backup & Recovery

- **If Render crashes or restarts:** All scheduled jobs, retry counts, YouTube video IDs, and encrypted connector tokens remain untouched in Supabase Postgres.
- **If a cloud worker dies mid-job:** The 30-minute lease (`lease_expires_at`) expires and the next cron run recovers the job automatically. Before calling `youtube.videos().insert()`, the worker checks both `cloud_scheduled_jobs.youtube_video_id` and `projects.youtube_video_id` to prevent duplicate uploads.
- **Manual Recovery:** In **Daily Auto → Cloud Scheduled Uploads Queue**, click **Retry** on any `failed` / `retry_pending` / `cancelled` job, or **Cancel** on pending jobs.
- **Keep `CONNECTOR_ENCRYPTION_KEY` backed up privately:** Never commit secrets to this public repository.
