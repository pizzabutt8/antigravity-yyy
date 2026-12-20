/**
 * Lapemint Render-Free Control Plane API (Cloudflare Worker)
 *
 * Handles lightweight scheduling, monitoring, manual worker dispatch,
 * health checks, and YouTube OAuth redirect landing using Supabase REST API
 * and GitHub Actions workflow_dispatch. Never exposes SUPABASE_SECRET_KEY.
 */

const VALID_PRIVACY = new Set(["public", "unlisted", "private"]);

function parseAllowedOrigins(env) {
  return (env.ALLOWED_ORIGINS || "http://localhost:5173")
    .split(",")
    .map((s) => s.trim().replace(/\/+$/, ""))
    .filter(Boolean);
}

function corsHeaders(request, env) {
  const origin = (request.headers.get("Origin") || "").replace(/\/+$/, "");
  const allowed = parseAllowedOrigins(env);
  const allowOrigin = allowed.includes(origin) || origin.endsWith(".pages.dev")
    ? origin
    : allowed[0] || "*";

  return {
    "Access-Control-Allow-Origin": allowOrigin,
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, Authorization",
    "Access-Control-Max-Age": "86400",
    Vary: "Origin",
  };
}

function json(data, status, request, env) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      ...corsHeaders(request, env),
    },
  });
}

function requireAdmin(request, env) {
  const expected = (env.ADMIN_API_TOKEN || "").trim();
  if (!expected) return true; // Optional: open if ADMIN_API_TOKEN is not configured
  const auth = request.headers.get("Authorization") || "";
  return auth === `Bearer ${expected}`;
}

function supabaseConfig(env) {
  const url = (env.SUPABASE_URL || "").trim().replace(/\/+$/, "");
  const key = (env.SUPABASE_SECRET_KEY || "").trim();
  if (!url || !key) return null;
  return { url, key };
}

async function sbFetch(env, path, init = {}) {
  const cfg = supabaseConfig(env);
  if (!cfg) {
    throw new Error("Supabase secrets (SUPABASE_URL / SUPABASE_SECRET_KEY) are not configured on this Worker.");
  }
  const headers = {
    apikey: cfg.key,
    Authorization: `Bearer ${cfg.key}`,
    "Content-Type": "application/json",
    ...(init.headers || {}),
  };
  const res = await fetch(`${cfg.url}/rest/v1/${path}`, { ...init, headers });
  const text = await res.text();
  let body = null;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    body = text;
  }
  if (!res.ok) {
    const msg = typeof body === "object" && body ? body.message || body.error || text : text;
    throw new Error(`Supabase HTTP ${res.status}: ${msg}`);
  }
  return body;
}

async function dispatchGitHubWorker(env, dryRun = false) {
  const token = (env.GITHUB_DISPATCH_TOKEN || "").trim();
  const repo = env.GITHUB_REPO || "pizzabutt8/antigravity-yyy";
  const workflow = env.GITHUB_WORKFLOW_FILE || "lapemint-cloud-worker.yml";
  const ref = env.GITHUB_REF || "main";

  if (!token) {
    throw new Error("GITHUB_DISPATCH_TOKEN is not configured on this Worker.");
  }
  const res = await fetch(
    `https://api.github.com/repos/${repo}/actions/workflows/${workflow}/dispatches`,
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`,
        Accept: "application/vnd.github+json",
        "User-Agent": "lapemint-cloudflare-worker",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        ref,
        inputs: { dry_run: dryRun ? "true" : "false" },
      }),
    }
  );
  if (!res.ok) {
    const text = await res.text();
    throw new Error(`GitHub dispatch HTTP ${res.status}: ${text.slice(0, 240)}`);
  }
  return { dispatched: true, repo, workflow, ref, dry_run: dryRun };
}

function makeId(prefix = "job") {
  const rand = crypto.randomUUID().replace(/-/g, "").slice(0, 12);
  return `${prefix}_${rand}`;
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname.replace(/\/+$/, "") || "/";

    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: corsHeaders(request, env) });
    }

    try {
      // Health check
      if (request.method === "GET" && (path === "/" || path === "/api/health")) {
        return json(
          {
            ok: true,
            service: "lapemint-cloud-api",
            runtime: "cloudflare-workers",
            render_free: true,
            supabase_configured: Boolean(supabaseConfig(env)),
            github_dispatch_configured: Boolean((env.GITHUB_DISPATCH_TOKEN || "").trim()),
            timezone: env.DEFAULT_TIMEZONE || "Asia/Kolkata",
          },
          200,
          request,
          env
        );
      }

      // YouTube OAuth callback landing page (preserves ?code= and ?state= for safe completion without leaking tokens)
      if (request.method === "GET" && path === "/api/connectors/youtube/oauth/callback") {
        const hasCode = url.searchParams.has("code");
        const errorParam = url.searchParams.get("error");
        const html = errorParam
          ? `<!doctype html><html><body style="font-family:sans-serif;padding:24px;background:#0f172a;color:#f8fafc;"><h2>YouTube OAuth cancelled or failed</h2><p>Error: ${errorParam.replace(/[<>&"']/g, "")}</p></body></html>`
          : hasCode
            ? `<!doctype html><html><body style="font-family:sans-serif;padding:24px;background:#0f172a;color:#f8fafc;"><h2>YouTube Authorization Received</h2><p>Copy the full URL from your browser address bar and paste it into Lapemint &rarr; Connectors &rarr; Manual OAuth Finish to save your refresh token securely.</p><p style="opacity:.7;font-size:13px;">Do not share this URL publicly; it contains a one-time authorization code.</p></body></html>`
            : `<!doctype html><html><body style="font-family:sans-serif;padding:24px;background:#0f172a;color:#f8fafc;"><h2>Lapemint OAuth Callback Ready</h2><p>No authorization code was included in this request.</p></body></html>`;
        return new Response(html, {
          status: errorParam ? 400 : 200,
          headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" },
        });
      }

      // Read daily schedule config
      if (request.method === "GET" && path === "/api/schedule") {
        const rows = await sbFetch(
          env,
          "cloud_schedule_config?id=eq.daily&select=id,enabled,daily_time_local,timezone,privacy_status,auto_approve_scripts,auto_publish,min_director_score,categories_json,last_run_at,next_run_at,updated_at"
        );
        return json(rows?.[0] || null, 200, request, env);
      }

      // Update daily schedule config
      if (request.method === "POST" && path === "/api/schedule") {
        if (!requireAdmin(request, env)) {
          return json({ error: "Unauthorized" }, 401, request, env);
        }
        const body = await request.json();
        const patch = {
          updated_at: new Date().toISOString(),
        };
        if (typeof body.enabled === "boolean") patch.enabled = body.enabled;
        if (typeof body.daily_time_local === "string" && /^\d{2}:\d{2}$/.test(body.daily_time_local)) {
          patch.daily_time_local = body.daily_time_local;
        }
        if (typeof body.timezone === "string" && body.timezone.trim()) {
          patch.timezone = body.timezone.trim();
        }
        if (typeof body.privacy_status === "string" && VALID_PRIVACY.has(body.privacy_status)) {
          patch.privacy_status = body.privacy_status;
        }
        if (typeof body.auto_approve_scripts === "boolean") {
          patch.auto_approve_scripts = body.auto_approve_scripts;
        }
        if (typeof body.auto_publish === "boolean") {
          patch.auto_publish = body.auto_publish;
        }
        if (Array.isArray(body.categories)) {
          patch.categories_json = JSON.stringify(body.categories);
        }
        const rows = await sbFetch(env, "cloud_schedule_config?id=eq.daily", {
          method: "PATCH",
          headers: { Prefer: "return=representation" },
          body: JSON.stringify(patch),
        });
        return json(rows?.[0] || patch, 200, request, env);
      }

      // List cloud jobs and recent runs
      if (request.method === "GET" && path === "/api/cloud-jobs") {
        const limit = Math.max(1, Math.min(Number(url.searchParams.get("limit") || 50), 200));
        const [jobs, runs] = await Promise.all([
          sbFetch(env, `cloud_scheduled_jobs?select=*&order=scheduled_for.desc&limit=${limit}`),
          sbFetch(env, `cloud_job_runs?select=*&order=started_at.desc&limit=${limit}`),
        ]);
        return json(
          {
            backend: "supabase_postgres_via_cloudflare_worker",
            timezone: env.DEFAULT_TIMEZONE || "Asia/Kolkata",
            jobs: jobs || [],
            runs: runs || [],
          },
          200,
          request,
          env
        );
      }

      // Schedule a new cloud upload / daily short job
      if (request.method === "POST" && path === "/api/cloud-jobs/schedule-project") {
        if (!requireAdmin(request, env)) {
          return json({ error: "Unauthorized" }, 401, request, env);
        }
        const body = await request.json();
        const scheduledFor = body.scheduled_for || body.scheduled_for_local;
        if (!scheduledFor) {
          return json({ error: "scheduled_for ISO timestamp is required" }, 400, request, env);
        }
        const jobId = makeId("job");
        const jobType = body.job_type === "daily_short" ? "daily_short" : "publish_project";
        const privacy = VALID_PRIVACY.has(body.privacy_status) ? body.privacy_status : "public";
        const idempotencyKey =
          body.idempotency_key ||
          `${jobType}:${body.project_id || "auto"}:${new Date(scheduledFor).toISOString().slice(0, 16)}`;

        const payload = {
          id: jobId,
          idempotency_key: idempotencyKey,
          job_type: jobType,
          project_id: body.project_id || "",
          title: body.title || "",
          description: body.description || "",
          tags_json: JSON.stringify(Array.isArray(body.tags) ? body.tags : []),
          category: body.category || "Minecraft Mysteries",
          privacy_status: privacy,
          auto_publish: Boolean(body.auto_publish),
          video_storage_key: body.video_storage_key || "",
          timezone: body.timezone || env.DEFAULT_TIMEZONE || "Asia/Kolkata",
          scheduled_for: new Date(scheduledFor).toISOString(),
          status: "scheduled",
          updated_at: new Date().toISOString(),
        };

        const rows = await sbFetch(env, "cloud_scheduled_jobs?on_conflict=idempotency_key", {
          method: "POST",
          headers: { Prefer: "resolution=ignore-duplicates,return=representation" },
          body: JSON.stringify(payload),
        });
        return json({ ok: true, job: rows?.[0] || payload }, 201, request, env);
      }

      // Retry a failed/retry_pending job
      const retryMatch = path.match(/^\/api\/cloud-jobs\/([^/]+)\/retry$/);
      if (request.method === "POST" && retryMatch) {
        if (!requireAdmin(request, env)) {
          return json({ error: "Unauthorized" }, 401, request, env);
        }
        const jobId = decodeURIComponent(retryMatch[1]);
        const rows = await sbFetch(
          env,
          `cloud_scheduled_jobs?id=eq.${encodeURIComponent(jobId)}`,
          {
            method: "PATCH",
            headers: { Prefer: "return=representation" },
            body: JSON.stringify({
              status: "scheduled",
              is_permanent_error: false,
              next_retry_at: null,
              locked_by: "",
              locked_at: null,
              lease_expires_at: null,
              updated_at: new Date().toISOString(),
            }),
          }
        );
        return json({ ok: true, job: rows?.[0] || null }, 200, request, env);
      }

      // Cancel a scheduled job
      const cancelMatch = path.match(/^\/api\/cloud-jobs\/([^/]+)\/cancel$/);
      if (request.method === "POST" && cancelMatch) {
        if (!requireAdmin(request, env)) {
          return json({ error: "Unauthorized" }, 401, request, env);
        }
        const jobId = decodeURIComponent(cancelMatch[1]);
        const rows = await sbFetch(
          env,
          `cloud_scheduled_jobs?id=eq.${encodeURIComponent(jobId)}`,
          {
            method: "PATCH",
            headers: { Prefer: "return=representation" },
            body: JSON.stringify({
              status: "cancelled",
              updated_at: new Date().toISOString(),
            }),
          }
        );
        return json({ ok: true, job: rows?.[0] || null }, 200, request, env);
      }

      // Trigger GitHub Actions cloud worker on demand
      if (request.method === "POST" && path === "/api/cloud-jobs/run-due") {
        if (!requireAdmin(request, env)) {
          return json({ error: "Unauthorized" }, 401, request, env);
        }
        const body = await request.json().catch(() => ({}));
        const result = await dispatchGitHubWorker(env, Boolean(body.dry_run));
        return json({ ok: true, ...result }, 202, request, env);
      }

      return json({ error: "Not found", path }, 404, request, env);
    } catch (err) {
      return json({ error: err instanceof Error ? err.message : String(err) }, 500, request, env);
    }
  },
};
