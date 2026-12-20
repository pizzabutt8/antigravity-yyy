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
    "Access-Control-Allow-Methods": "GET, POST, PATCH, DELETE, OPTIONS",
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

const IMAGE_BUCKET = "studio-state";
const ALLOWED_IMAGE_EXT = new Set([".png", ".jpg", ".jpeg", ".webp"]);
const ALLOWED_IMAGE_MIME = new Set(["image/png", "image/jpeg", "image/webp"]);
const MAX_IMAGE_BYTES = 15 * 1024 * 1024; // 15 MB per image

function sanitizeFilename(name) {
  const base = String(name || "image.png").split(/[/\\]/).pop() || "image.png";
  const cleaned = base.replace(/[^a-zA-Z0-9._-]+/g, "_").replace(/^_+|_+$/g, "");
  return cleaned.slice(0, 120) || "image.png";
}

function getExt(name) {
  const i = name.lastIndexOf(".");
  return i >= 0 ? name.slice(i).toLowerCase() : "";
}

async function sha256Hex(bytes) {
  const buf = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(buf))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

function encodeStorageKey(k) {
  return String(k || "")
    .replace(/^\/+/, "")
    .split("/")
    .map((seg) => encodeURIComponent(seg))
    .join("/");
}

async function sbStorageList(env, prefix, limit = 1000) {
  const cfg = supabaseConfig(env);
  if (!cfg) throw new Error("Supabase not configured");
  const res = await fetch(`${cfg.url}/storage/v1/object/list/${IMAGE_BUCKET}`, {
    method: "POST",
    headers: {
      apikey: cfg.key,
      Authorization: `Bearer ${cfg.key}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ prefix, limit, offset: 0, sortBy: { column: "name", order: "asc" } }),
  });
  if (!res.ok) return [];
  const data = await res.json();
  return Array.isArray(data) ? data : [];
}

async function sbStorageListRecursive(env, rootPrefix) {
  const found = [];
  const stack = [rootPrefix.replace(/^\/+|\/+$/g, "")];
  let safety = 0;
  while (stack.length > 0 && safety < 50) {
    safety += 1;
    const cur = stack.pop();
    const items = await sbStorageList(env, cur, 1000);
    for (const item of items) {
      const name = String(item?.name || "").replace(/^\/+|\/+$/g, "");
      if (!name || name === ".emptyFolderPlaceholder") continue;
      const fullKey = cur ? `${cur}/${name}` : name;
      if (item.id === null) {
        if (fullKey !== "image_pack/cloud_packs") stack.push(fullKey);
      } else {
        found.push({
          storage_key: fullKey,
          file_name: name,
          folder: cur,
          file_size: Number(item?.metadata?.size || 0),
        });
      }
    }
  }
  return found;
}

async function sbStorageUpload(env, storageKey, bytes, mimeType) {
  const cfg = supabaseConfig(env);
  if (!cfg) throw new Error("Supabase not configured");
  const res = await fetch(
    `${cfg.url}/storage/v1/object/${IMAGE_BUCKET}/${encodeStorageKey(storageKey)}`,
    {
      method: "POST",
      headers: {
        apikey: cfg.key,
        Authorization: `Bearer ${cfg.key}`,
        "Content-Type": mimeType || "application/octet-stream",
        "x-upsert": "true",
      },
      body: bytes,
    }
  );
  if (!res.ok) {
    const txt = await res.text();
    throw new Error(`Supabase Storage upload HTTP ${res.status}: ${txt.slice(0, 200)}`);
  }
}

async function sbStorageDelete(env, keys) {
  if (!keys.length) return;
  const cfg = supabaseConfig(env);
  if (!cfg) throw new Error("Supabase not configured");
  await fetch(`${cfg.url}/storage/v1/object/${IMAGE_BUCKET}`, {
    method: "DELETE",
    headers: {
      apikey: cfg.key,
      Authorization: `Bearer ${cfg.key}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ prefixes: keys }),
  });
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

      // ──────────────────────────────────────────────────────────────────
      // Persistent Image Pack Library (reuses Supabase bucket `studio-state`)
      // ──────────────────────────────────────────────────────────────────
      if (request.method === "GET" && path === "/api/cloud-image-packs") {
        let packs = [];
        let assets = [];
        let tablesReady = true;
        try {
          [packs, assets] = await Promise.all([
            sbFetch(env, "cloud_image_packs?select=*&order=created_at.desc"),
            sbFetch(env, "cloud_image_assets?select=*&order=created_at.desc&limit=500"),
          ]);
        } catch (err) {
          tablesReady = false;
          packs = [];
          assets = [];
        }
        const includeLegacy = url.searchParams.get("include_legacy") !== "0";
        const legacyFiles = includeLegacy ? await sbStorageListRecursive(env, "image_pack") : [];
        const byFolder = new Map();
        for (const f of legacyFiles) {
          const seg = f.folder.replace(/^image_pack\/?/, "") || "root";
          if (!byFolder.has(seg)) byFolder.set(seg, []);
          byFolder.get(seg).push(f);
        }
        const legacyPacks = Array.from(byFolder.entries()).map(([folder, files]) => ({
          id: `legacy_${folder.replace(/[^a-zA-Z0-9_-]/g, "_")}`,
          name: folder,
          description: "Existing Supabase image pack (read-only protected)",
          category: "legacy",
          enabled: true,
          source_type: "legacy_supabase",
          image_count: files.length,
          total_bytes: files.reduce((s, x) => s + (x.file_size || 0), 0),
          images: files.slice(0, 60).map((f) => ({
            id: f.storage_key,
            file_name: f.file_name,
            storage_key: f.storage_key,
            file_size: f.file_size,
            enabled: true,
          })),
        }));

        const assetsByPack = new Map();
        for (const a of assets || []) {
          if (!assetsByPack.has(a.pack_id)) assetsByPack.set(a.pack_id, []);
          assetsByPack.get(a.pack_id).push(a);
        }
        const enrichedPacks = (packs || []).map((p) => ({
          ...p,
          images: assetsByPack.get(p.id) || [],
        }));

        return json(
          {
            bucket: IMAGE_BUCKET,
            storage_prefix: "image_pack/cloud_packs/",
            tables_ready: tablesReady,
            packs: enrichedPacks,
            legacy_packs: legacyPacks,
            legacy_image_count: legacyFiles.length,
          },
          200,
          request,
          env
        );
      }

      if (request.method === "POST" && path === "/api/cloud-image-packs") {
        if (!requireAdmin(request, env)) {
          return json({ error: "Unauthorized" }, 401, request, env);
        }
        const body = await request.json();
        const name = String(body.name || "").trim().slice(0, 80);
        if (!name) return json({ error: "Pack name is required." }, 400, request, env);
        const id = makeId("cpack");
        const now = new Date().toISOString();
        const rows = await sbFetch(env, "cloud_image_packs", {
          method: "POST",
          headers: { Prefer: "return=representation" },
          body: JSON.stringify({
            id,
            name,
            description: String(body.description || "").trim().slice(0, 300),
            category: String(body.category || "minecraft").trim().slice(0, 40),
            enabled: body.enabled !== false,
            source_type: "cloud_upload",
            image_count: 0,
            total_bytes: 0,
            created_at: now,
            updated_at: now,
          }),
        });
        return json({ ok: true, pack: rows?.[0] || { id, name } }, 201, request, env);
      }

      const packPatchMatch = path.match(/^\/api\/cloud-image-packs\/([^/]+)$/);
      if (request.method === "PATCH" && packPatchMatch) {
        if (!requireAdmin(request, env)) {
          return json({ error: "Unauthorized" }, 401, request, env);
        }
        const packId = decodeURIComponent(packPatchMatch[1]);
        const body = await request.json();
        const patch = { updated_at: new Date().toISOString() };
        if (typeof body.name === "string" && body.name.trim()) patch.name = body.name.trim().slice(0, 80);
        if (typeof body.description === "string") patch.description = body.description.trim().slice(0, 300);
        if (typeof body.category === "string" && body.category.trim()) patch.category = body.category.trim().slice(0, 40);
        if (typeof body.enabled === "boolean") patch.enabled = body.enabled;
        const rows = await sbFetch(env, `cloud_image_packs?id=eq.${encodeURIComponent(packId)}`, {
          method: "PATCH",
          headers: { Prefer: "return=representation" },
          body: JSON.stringify(patch),
        });
        return json({ ok: true, pack: rows?.[0] || null }, 200, request, env);
      }

      if (request.method === "DELETE" && packPatchMatch) {
        if (!requireAdmin(request, env)) {
          return json({ error: "Unauthorized" }, 401, request, env);
        }
        const packId = decodeURIComponent(packPatchMatch[1]);
        if (packId.startsWith("legacy_")) {
          return json({ error: "Legacy Supabase image packs are protected from deletion." }, 403, request, env);
        }
        const assets = await sbFetch(env, `cloud_image_assets?pack_id=eq.${encodeURIComponent(packId)}&select=storage_key`);
        const keys = (assets || []).map((a) => a.storage_key).filter(Boolean);
        await sbStorageDelete(env, keys);
        await sbFetch(env, `cloud_image_packs?id=eq.${encodeURIComponent(packId)}`, { method: "DELETE" });
        return json({ ok: true, deleted_images: keys.length }, 200, request, env);
      }

      const packUploadMatch = path.match(/^\/api\/cloud-image-packs\/([^/]+)\/upload$/);
      if (request.method === "POST" && packUploadMatch) {
        if (!requireAdmin(request, env)) {
          return json({ error: "Unauthorized" }, 401, request, env);
        }
        const packId = decodeURIComponent(packUploadMatch[1]);
        const form = await request.formData();
        const file = form.get("file");
        if (!file || typeof file === "string") {
          return json({ error: "Missing multipart 'file' field." }, 400, request, env);
        }
        const cleanName = sanitizeFilename(file.name);
        const ext = getExt(cleanName);
        if (!ALLOWED_IMAGE_EXT.has(ext)) {
          return json({ error: `Unsupported file type '${ext}'. Allowed: PNG, JPG, JPEG, WEBP.` }, 400, request, env);
        }
        const mime = ALLOWED_IMAGE_MIME.has(file.type)
          ? file.type
          : ext === ".png" ? "image/png" : ext === ".webp" ? "image/webp" : "image/jpeg";
        const buf = await file.arrayBuffer();
        if (buf.byteLength === 0) return json({ error: "File is empty." }, 400, request, env);
        if (buf.byteLength > MAX_IMAGE_BYTES) {
          return json({ error: `File exceeds 15 MB limit (${(buf.byteLength / 1024 / 1024).toFixed(1)} MB).` }, 413, request, env);
        }

        const hash = await sha256Hex(buf);
        const dup = await sbFetch(
          env,
          `cloud_image_assets?pack_id=eq.${encodeURIComponent(packId)}&file_hash=eq.${hash}&select=id,file_name`
        );
        if (Array.isArray(dup) && dup.length > 0) {
          return json({ ok: true, duplicate: true, asset: dup[0], message: "Duplicate image skipped." }, 200, request, env);
        }

        const assetId = makeId("cimg");
        const storageKey = `image_pack/cloud_packs/${packId}/${assetId}_${cleanName}`;
        await sbStorageUpload(env, storageKey, buf, mime);

        const rows = await sbFetch(env, "cloud_image_assets", {
          method: "POST",
          headers: { Prefer: "return=representation" },
          body: JSON.stringify({
            id: assetId,
            pack_id: packId,
            file_name: cleanName,
            storage_key: storageKey,
            mime_type: mime,
            file_size: buf.byteLength,
            file_hash: hash,
            enabled: true,
          }),
        });

        // Refresh pack aggregates
        const allPackAssets = await sbFetch(env, `cloud_image_assets?pack_id=eq.${encodeURIComponent(packId)}&select=file_size`);
        const totalBytes = (allPackAssets || []).reduce((s, x) => s + Number(x.file_size || 0), 0);
        await sbFetch(env, `cloud_image_packs?id=eq.${encodeURIComponent(packId)}`, {
          method: "PATCH",
          body: JSON.stringify({
            image_count: (allPackAssets || []).length,
            total_bytes: totalBytes,
            updated_at: new Date().toISOString(),
          }),
        });

        return json({ ok: true, duplicate: false, asset: rows?.[0] || { id: assetId, storage_key: storageKey } }, 201, request, env);
      }

      const imgDeleteMatch = path.match(/^\/api\/cloud-image-packs\/([^/]+)\/images\/([^/]+)$/);
      if (request.method === "DELETE" && imgDeleteMatch) {
        if (!requireAdmin(request, env)) {
          return json({ error: "Unauthorized" }, 401, request, env);
        }
        const packId = decodeURIComponent(imgDeleteMatch[1]);
        const imageId = decodeURIComponent(imgDeleteMatch[2]);
        const rows = await sbFetch(env, `cloud_image_assets?id=eq.${encodeURIComponent(imageId)}&pack_id=eq.${encodeURIComponent(packId)}&select=storage_key`);
        const keys = (rows || []).map((r) => r.storage_key).filter(Boolean);
        await sbStorageDelete(env, keys);
        await sbFetch(env, `cloud_image_assets?id=eq.${encodeURIComponent(imageId)}`, { method: "DELETE" });

        const allPackAssets = await sbFetch(env, `cloud_image_assets?pack_id=eq.${encodeURIComponent(packId)}&select=file_size`);
        await sbFetch(env, `cloud_image_packs?id=eq.${encodeURIComponent(packId)}`, {
          method: "PATCH",
          body: JSON.stringify({
            image_count: (allPackAssets || []).length,
            total_bytes: (allPackAssets || []).reduce((s, x) => s + Number(x.file_size || 0), 0),
            updated_at: new Date().toISOString(),
          }),
        });
        return json({ ok: true, deleted: imageId }, 200, request, env);
      }

      // Authenticated preview proxy for private Supabase Storage images (never exposes SUPABASE_SECRET_KEY)
      if (request.method === "GET" && path === "/api/cloud-image-packs/file") {
        const key = (url.searchParams.get("key") || "").replace(/^\/+/, "");
        if (!key.startsWith("image_pack/") || key.includes("..")) {
          return json({ error: "Invalid storage key." }, 400, request, env);
        }
        const cfg = supabaseConfig(env);
        if (!cfg) return json({ error: "Supabase not configured." }, 500, request, env);
        const r = await fetch(`${cfg.url}/storage/v1/object/${IMAGE_BUCKET}/${encodeStorageKey(key)}`, {
          headers: { apikey: cfg.key, Authorization: `Bearer ${cfg.key}` },
        });
        if (!r.ok) return json({ error: "Image not found." }, r.status, request, env);
        return new Response(r.body, {
          status: 200,
          headers: {
            "Content-Type": r.headers.get("Content-Type") || "image/png",
            "Cache-Control": "public, max-age=3600",
            ...corsHeaders(request, env),
          },
        });
      }

      return json({ error: "Not found", path }, 404, request, env);
    } catch (err) {
      return json({ error: err instanceof Error ? err.message : String(err) }, 500, request, env);
    }
  },
};
