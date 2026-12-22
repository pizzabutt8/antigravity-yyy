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

function timingSafeEqual(a, b) {
  const s1 = String(a || "");
  const s2 = String(b || "");
  if (s1.length !== s2.length || s1.length === 0) return false;
  let diff = 0;
  for (let i = 0; i < s1.length; i += 1) {
    diff |= s1.charCodeAt(i) ^ s2.charCodeAt(i);
  }
  return diff === 0;
}

function requireAdmin(request, env) {
  const expected = (env.ADMIN_API_TOKEN || "").trim();
  if (!expected) return true; // Legacy endpoints keep existing behavior unless ADMIN_API_TOKEN is set
  const auth = request.headers.get("Authorization") || "";
  const token = auth.startsWith("Bearer ") ? auth.slice(7).trim() : "";
  return timingSafeEqual(token, expected);
}

/**
 * STRICT fail-closed admin check for ALL /api/review* endpoints.
 * Returns null if authorized, or a Response (503 if token unset, 401 if invalid).
 */
function requireStrictReviewAdmin(request, env, allowQueryToken = false) {
  const expected = (env.ADMIN_API_TOKEN || "").trim();
  if (!expected) {
    return json(
      {
        error: "ADMIN_API_TOKEN is not configured on this Cloudflare Worker. Set it via `npx wrangler secret put ADMIN_API_TOKEN` before using Video Review endpoints.",
        code: "admin_token_not_configured",
      },
      503,
      request,
      env
    );
  }
  const auth = request.headers.get("Authorization") || "";
  let token = auth.startsWith("Bearer ") ? auth.slice(7).trim() : "";
  if (!token && allowQueryToken) {
    const reqUrl = new URL(request.url);
    token = (reqUrl.searchParams.get("token") || "").trim();
  }
  if (!timingSafeEqual(token, expected)) {
    return json({ error: "Unauthorized: valid Admin API token required.", code: "unauthorized" }, 401, request, env);
  }
  return null;
}

const VALID_JOB_ID = /^[a-zA-Z0-9_-]{4,80}$/;

function parseJsonArray(raw) {
  try {
    const arr = typeof raw === "string" ? JSON.parse(raw) : raw;
    return Array.isArray(arr) ? arr : [];
  } catch {
    return [];
  }
}

function normalizeReviewJob(row) {
  if (!row) return null;
  return {
    ...row,
    tags: parseJsonArray(row.tags_json),
    previous_topics: parseJsonArray(row.previous_topics_json),
    auto_publish: Boolean(row.auto_publish),
    replacement_count: Number(row.replacement_count || 0),
    max_replacements: Number(row.max_replacements || 3),
    duration_sec: Number(row.duration_sec || 0),
  };
}

async function streamSupabaseRender(env, storageKey, rangeHeader) {
  const cfg = supabaseConfig(env);
  if (!cfg) return new Response("Supabase not configured", { status: 500 });
  const cleanKey = String(storageKey || "").replace(/^\/+/, "");
  if (!cleanKey.startsWith("renders/") || cleanKey.includes("..")) {
    return new Response("Invalid render storage key", { status: 400 });
  }

  // 1. Try direct single-object MP4 first (supports HTTP Range requests natively!)
  const headers = { apikey: cfg.key, Authorization: `Bearer ${cfg.key}` };
  if (rangeHeader) headers.Range = rangeHeader;
  const direct = await fetch(
    `${cfg.url}/storage/v1/object/${IMAGE_BUCKET}/${encodeStorageKey(cleanKey)}`,
    { headers }
  );
  if (direct.ok || direct.status === 206) {
    const outHeaders = new Headers();
    outHeaders.set("Content-Type", direct.headers.get("Content-Type") || "video/mp4");
    outHeaders.set("Accept-Ranges", "bytes");
    outHeaders.set("Cache-Control", "private, max-age=300");
    for (const h of ["Content-Length", "Content-Range"]) {
      const v = direct.headers.get(h);
      if (v) outHeaders.set(h, v);
    }
    return { status: direct.status, headers: outHeaders, body: direct.body };
  }

  // 2. Fallback for chunked MP4 (>16 MB stored as `.manifest.json` + `.partNNN`)
  const manifestRes = await fetch(
    `${cfg.url}/storage/v1/object/${IMAGE_BUCKET}/${encodeStorageKey(`${cleanKey}.manifest.json`)}`,
    { headers: { apikey: cfg.key, Authorization: `Bearer ${cfg.key}` } }
  );
  if (!manifestRes.ok) {
    return { status: 404, error: "Rendered MP4 not found in Supabase Storage." };
  }
  const meta = await manifestRes.json();
  const totalSize = Number(meta?.size || 0);
  const parts = Number(meta?.parts || 0);
  if (parts <= 0) {
    return { status: 404, error: "Invalid chunk manifest for rendered MP4." };
  }

  const stream = new ReadableStream({
    async start(controller) {
      try {
        for (let idx = 0; idx < parts; idx += 1) {
          const partKey = `${cleanKey}.part${String(idx).padStart(3, "0")}`;
          const pr = await fetch(
            `${cfg.url}/storage/v1/object/${IMAGE_BUCKET}/${encodeStorageKey(partKey)}`,
            { headers: { apikey: cfg.key, Authorization: `Bearer ${cfg.key}` } }
          );
          if (!pr.ok || !pr.body) {
            throw new Error(`Missing video chunk ${partKey}`);
          }
          const reader = pr.body.getReader();
          while (true) {
            const { done, value } = await reader.read();
            if (done) break;
            if (value) controller.enqueue(value);
          }
        }
        controller.close();
      } catch (err) {
        controller.error(err);
      }
    },
  });
  const outHeaders = new Headers();
  outHeaders.set("Content-Type", "video/mp4");
  outHeaders.set("Cache-Control", "private, max-age=300");
  if (totalSize > 0) outHeaders.set("Content-Length", String(totalSize));
  return { status: 200, headers: outHeaders, body: stream };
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

async function dispatchGitHubWorker(env, dryRun = false, processQueueOnly = false) {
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
        inputs: {
          dry_run: dryRun ? "true" : "false",
          process_queue_only: processQueueOnly ? "true" : "false",
        },
      }),
    }
  );
  if (!res.ok) {
    const text = await res.text();
    throw new Error(`GitHub dispatch HTTP ${res.status}: ${text.slice(0, 240)}`);
  }
  return {
    dispatched: true,
    repo,
    workflow,
    ref,
    dry_run: dryRun,
    process_queue_only: processQueueOnly,
  };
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

// ──────────────────────────────────────────────────────────────────
// Google Drive helpers for Parkour Background Library (server-side only)
// ──────────────────────────────────────────────────────────────────
const DRIVE_API = "https://www.googleapis.com/drive/v3";
const DRIVE_UPLOAD_API = "https://www.googleapis.com/upload/drive/v3";
const DRIVE_FOLDER_NAME = "Lapemint_Background_Library";
const SUPPORTED_VIDEO_EXT = new Set([".mp4", ".mov", ".mkv", ".webm", ".avi"]);
const VALID_DRIVE_ID = /^[A-Za-z0-9_-]+$/;

function driveClientConfigured(env) {
  return Boolean(
    (env.GOOGLE_DRIVE_CLIENT_ID || "").trim() &&
      (env.GOOGLE_DRIVE_CLIENT_SECRET || "").trim()
  );
}

async function getStoredDriveRefreshToken(env) {
  const fromEnv = (env.GOOGLE_DRIVE_REFRESH_TOKEN || "").trim();
  if (fromEnv) return { token: fromEnv, source: "worker_secret" };
  try {
    const rows = await sbFetch(env, "cloud_ai_keys?id=eq.google_drive_refresh_token&select=api_key&limit=1");
    const val = String(rows?.[0]?.api_key || "").trim();
    if (val) return { token: val, source: "supabase_service_role" };
  } catch (_err) {
    // ignore if table unavailable
  }
  return { token: "", source: "" };
}

async function isDriveFullyConfigured(env) {
  if (!driveClientConfigured(env)) return { ok: false, missing: ["GOOGLE_DRIVE_CLIENT_ID", "GOOGLE_DRIVE_CLIENT_SECRET"], source: "" };
  const rt = await getStoredDriveRefreshToken(env);
  if (!rt.token) return { ok: false, missing: ["GOOGLE_DRIVE_REFRESH_TOKEN"], source: "" };
  return { ok: true, missing: [], source: rt.source };
}

function driveConfigured(env) {
  return Boolean(
    driveClientConfigured(env) && (env.GOOGLE_DRIVE_REFRESH_TOKEN || "").trim()
  );
}

async function signDriveOAuthState(env, ts) {
  const keyText = (env.ADMIN_API_TOKEN || env.GOOGLE_DRIVE_CLIENT_SECRET || "").trim();
  const key = await crypto.subtle.importKey(
    "raw",
    new TextEncoder().encode(keyText),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"]
  );
  const sig = await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(`drive_connect:${ts}`));
  const hex = Array.from(new Uint8Array(sig)).map((b) => b.toString(16).padStart(2, "0")).join("").slice(0, 32);
  return `drive_connect:${ts}:${hex}`;
}

async function verifyDriveOAuthState(env, stateStr) {
  const parts = String(stateStr || "").split(":");
  if (parts.length !== 3 || parts[0] !== "drive_connect") return false;
  const ts = Number(parts[1]);
  if (!Number.isFinite(ts) || Math.abs(Date.now() - ts) > 15 * 60 * 1000) return false;
  const expected = await signDriveOAuthState(env, parts[1]);
  return timingSafeEqual(stateStr, expected);
}

async function getDriveAccessToken(env) {
  if (!driveClientConfigured(env)) {
    throw new Error("Google Drive OAuth Client ID / Secret are not set on the Cloudflare Worker.");
  }
  const rt = await getStoredDriveRefreshToken(env);
  if (!rt.token) {
    throw new Error("Google Drive is not authorized yet. Click 'Connect Google Drive' in Parkour Library.");
  }
  const body = new URLSearchParams({
    client_id: env.GOOGLE_DRIVE_CLIENT_ID.trim(),
    client_secret: env.GOOGLE_DRIVE_CLIENT_SECRET.trim(),
    refresh_token: rt.token,
    grant_type: "refresh_token",
  });
  const res = await fetch("https://oauth2.googleapis.com/token", {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok || !data.access_token) {
    throw new Error(`Google Drive token refresh failed (HTTP ${res.status}): ${data.error_description || data.error || "unknown"}`);
  }
  return data.access_token;
}

function validateDriveUploadUrl(sessionUrl) {
  let parsed;
  try {
    parsed = new URL(sessionUrl);
  } catch {
    throw new Error("Invalid Google Drive upload session URL.");
  }
  if (
    parsed.protocol !== "https:" ||
    parsed.hostname !== "www.googleapis.com" ||
    parsed.username ||
    parsed.password ||
    parsed.pathname !== "/upload/drive/v3/files" ||
    parsed.searchParams.get("uploadType") !== "resumable" ||
    !parsed.searchParams.get("upload_id")
  ) {
    throw new Error("Invalid Google Drive upload session URL.");
  }
  return sessionUrl;
}

async function ensureDriveFolder(accessToken) {
  const q = `mimeType='application/vnd.google-apps.folder' and name='${DRIVE_FOLDER_NAME}' and trashed=false`;
  const listRes = await fetch(
    `${DRIVE_API}/files?q=${encodeURIComponent(q)}&pageSize=20&fields=${encodeURIComponent("files(id,name)")}`,
    { headers: { Authorization: `Bearer ${accessToken}` } }
  );
  if (!listRes.ok) {
    throw new Error(`Google Drive folder lookup failed (HTTP ${listRes.status})`);
  }
  const listData = await listRes.json();
  if (Array.isArray(listData?.files) && listData.files.length > 0) {
    return listData.files[0].id;
  }
  const createRes = await fetch(`${DRIVE_API}/files?fields=id,name`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${accessToken}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      name: DRIVE_FOLDER_NAME,
      mimeType: "application/vnd.google-apps.folder",
    }),
  });
  if (!createRes.ok) {
    throw new Error(`Google Drive folder creation failed (HTTP ${createRes.status})`);
  }
  const created = await createRes.json();
  return created.id;
}

async function listDriveVideos(accessToken, folderId) {
  const out = [];
  let pageToken = "";
  const fields = "nextPageToken,files(id,name,size,mimeType,createdTime,modifiedTime,md5Checksum,webViewLink,thumbnailLink,videoMediaMetadata)";
  for (let i = 0; i < 20; i += 1) {
    const qs = new URLSearchParams({
      q: `'${folderId}' in parents and trashed=false`,
      pageSize: "200",
      orderBy: "createdTime desc",
      fields,
    });
    if (pageToken) qs.set("pageToken", pageToken);
    const res = await fetch(`${DRIVE_API}/files?${qs.toString()}`, {
      headers: { Authorization: `Bearer ${accessToken}` },
    });
    if (!res.ok) {
      throw new Error(`Google Drive list failed (HTTP ${res.status})`);
    }
    const payload = await res.json();
    for (const item of payload?.files || []) {
      if (String(item.mimeType || "").startsWith("video/")) {
        out.push(item);
      }
    }
    pageToken = payload?.nextPageToken || "";
    if (!pageToken) break;
  }
  return out;
}

async function makeParkourIdFromDriveId(driveFileId) {
  const bytes = new TextEncoder().encode(String(driveFileId));
  const hex = await sha256Hex(bytes);
  return `gp_drive_${hex.slice(0, 12)}`;
}

async function driveItemToRow(item, existingActive = true) {
  const id = await makeParkourIdFromDriveId(item.id);
  const vm = item.videoMediaMetadata || {};
  return {
    id,
    drive_file_id: String(item.id),
    title: String(item.name || "Background video").slice(0, 160),
    mime_type: String(item.mimeType || "video/mp4"),
    file_size_bytes: Number(item.size || 0),
    duration_sec: Number(vm.durationMillis || 0) / 1000,
    width: Number(vm.width || 0),
    height: Number(vm.height || 0),
    drive_md5_checksum: String(item.md5Checksum || ""),
    drive_modified_time: String(item.modifiedTime || ""),
    drive_web_view_link: String(item.webViewLink || ""),
    thumbnail_url: String(item.thumbnailLink || ""),
    is_active: existingActive,
    upload_status: "ready",
    created_at: item.createdTime || new Date().toISOString(),
    updated_at: new Date().toISOString(),
  };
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
            mandatory_review: true,
            supabase_configured: Boolean(supabaseConfig(env)),
            github_dispatch_configured: Boolean((env.GITHUB_DISPATCH_TOKEN || "").trim()),
            admin_auth_configured: Boolean((env.ADMIN_API_TOKEN || "").trim()),
            timezone: env.DEFAULT_TIMEZONE || "Asia/Kolkata",
          },
          200,
          request,
          env
        );
      }

      // YouTube / Google Drive OAuth callback handler
      if (request.method === "GET" && path === "/api/connectors/youtube/oauth/callback") {
        const codeParam = url.searchParams.get("code") || "";
        const stateParam = url.searchParams.get("state") || "";
        const errorParam = url.searchParams.get("error");

        // Automatic 1-click Google Drive connect when state is HMAC-signed `drive_connect:...`
        if (stateParam.startsWith("drive_connect:")) {
          if (errorParam) {
            return new Response(
              `<!doctype html><html><body style="font-family:sans-serif;padding:24px;background:#0f172a;color:#f8fafc;"><h2>Google Drive Connection Cancelled</h2><p>Error: ${errorParam.replace(/[<>&"']/g, "")}</p></body></html>`,
              { status: 400, headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" } }
            );
          }
          const stateOk = await verifyDriveOAuthState(env, stateParam);
          if (!stateOk || !codeParam) {
            return new Response(
              `<!doctype html><html><body style="font-family:sans-serif;padding:24px;background:#0f172a;color:#f8fafc;"><h2>Invalid or expired Google Drive OAuth session</h2><p>Please return to Lapemint Parkour Library and click Connect Google Drive again.</p></body></html>`,
              { status: 400, headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" } }
            );
          }
          try {
            const redirectUri = `${url.origin}/api/connectors/youtube/oauth/callback`;
            const tokRes = await fetch("https://oauth2.googleapis.com/token", {
              method: "POST",
              headers: { "Content-Type": "application/x-www-form-urlencoded" },
              body: new URLSearchParams({
                code: codeParam,
                client_id: (env.GOOGLE_DRIVE_CLIENT_ID || "").trim(),
                client_secret: (env.GOOGLE_DRIVE_CLIENT_SECRET || "").trim(),
                redirect_uri: redirectUri,
                grant_type: "authorization_code",
              }),
            });
            const tokData = await tokRes.json().catch(() => ({}));
            if (!tokRes.ok || !tokData.refresh_token) {
              throw new Error(tokData.error_description || tokData.error || `No refresh_token returned (HTTP ${tokRes.status})`);
            }
            const rt = String(tokData.refresh_token).trim();
            await sbFetch(env, "cloud_ai_keys?on_conflict=id", {
              method: "POST",
              headers: { Prefer: "resolution=merge-duplicates,return=minimal" },
              body: JSON.stringify({
                id: "google_drive_refresh_token",
                api_key: rt,
                key_hint: `••••${rt.slice(-4)}`,
                updated_at: new Date().toISOString(),
              }),
            });
            // Ensure folder exists & verify Drive access live right away
            let folderMsg = DRIVE_FOLDER_NAME;
            try {
              const folderId = await ensureDriveFolder(tokData.access_token);
              folderMsg = `${DRIVE_FOLDER_NAME} (${folderId.slice(0, 8)}…)`;
            } catch (_err) {
              // ignore folder preview failure
            }
            return new Response(
              `<!doctype html><html><body style="font-family:sans-serif;padding:32px;background:#0b1020;color:#f8fafc;text-align:center;"><h2 style="color:#34d399;">✅ Google Drive Connected!</h2><p>Folder verified: <strong>${folderMsg}</strong></p><p style="opacity:.8;">Your refresh token is stored securely in Supabase (<code>service_role</code> only) — never exposed to browsers.</p><p><a href="https://lapemint.pages.dev/" style="display:inline-block;margin-top:12px;padding:10px 18px;border-radius:10px;background:#10b981;color:#020617;font-weight:700;text-decoration:none;">Return to Lapemint Dashboard</a></p></body></html>`,
              { status: 200, headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" } }
            );
          } catch (err) {
            const safeMsg = (err instanceof Error ? err.message : String(err)).replace(/[<>&"']/g, "");
            return new Response(
              `<!doctype html><html><body style="font-family:sans-serif;padding:24px;background:#0f172a;color:#f8fafc;"><h2 style="color:#fb7185;">Google Drive Connection Failed</h2><p>${safeMsg}</p></body></html>`,
              { status: 500, headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" } }
            );
          }
        }

        const hasCode = Boolean(codeParam);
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
        // Mandatory human review: auto_publish is always enforced false on schedule config.
        patch.auto_publish = false;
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

        // Mandatory video review: scheduled jobs NEVER bypass human review.
        const initialStatus = jobType === "daily_short" ? "scheduled" : "pending_review";
        const storageKey = body.video_storage_key || "";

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
          auto_publish: false,
          video_storage_key: storageKey,
          review_video_storage_key: body.review_video_storage_key || storageKey,
          timezone: body.timezone || env.DEFAULT_TIMEZONE || "Asia/Kolkata",
          scheduled_for: new Date(scheduledFor).toISOString(),
          status: initialStatus,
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

      // Trigger GitHub Actions cloud worker on demand (processes due queue / approved uploads)
      if (request.method === "POST" && path === "/api/cloud-jobs/run-due") {
        if (!requireAdmin(request, env)) {
          return json({ error: "Unauthorized" }, 401, request, env);
        }
        const body = await request.json().catch(() => ({}));
        const processQueueOnly = body.process_queue_only !== false;
        const result = await dispatchGitHubWorker(env, Boolean(body.dry_run), processQueueOnly);
        return json({ ok: true, ...result }, 202, request, env);
      }

      // ──────────────────────────────────────────────────────────────────
      // Protected Manual Generation Trigger (STRICT ADMIN AUTH)
      // Creates ONE unique manual daily_short job (auto_publish=false -> pending_review)
      // and dispatches GitHub Actions in process_queue_only mode so no duplicate job is created.
      // ──────────────────────────────────────────────────────────────────
      if (request.method === "POST" && path === "/api/review/generate-now") {
        const authErr = requireStrictReviewAdmin(request, env);
        if (authErr) return authErr;

        const body = await request.json().catch(() => ({}));
        const now = new Date().toISOString();
        const cfgRows = await sbFetch(
          env,
          "cloud_schedule_config?id=eq.daily&select=timezone,privacy_status,categories_json&limit=1"
        ).catch(() => []);
        const cfg = cfgRows?.[0] || {};
        const cats = parseJsonArray(cfg.categories_json);
        const category =
          (typeof body.category === "string" && body.category.trim()) ||
          cats[0] ||
          "Minecraft Mysteries";
        const privacy = VALID_PRIVACY.has(body.privacy_status)
          ? body.privacy_status
          : (VALID_PRIVACY.has(cfg.privacy_status) ? cfg.privacy_status : "public");
        const reqKeyRaw = typeof body.request_id === "string" ? body.request_id.trim() : "";
        const reqKey = reqKeyRaw && VALID_JOB_ID.test(reqKeyRaw) ? reqKeyRaw : makeId("req");
        const idempotencyKey = `manual:ui:${reqKey}`;

        const istTime = new Date().toLocaleString("en-IN", {
          timeZone: "Asia/Kolkata",
          day: "2-digit",
          month: "short",
          hour: "2-digit",
          minute: "2-digit",
          hour12: false,
        });

        const payload = {
          id: makeId("job"),
          idempotency_key: idempotencyKey,
          job_type: "daily_short",
          project_id: "",
          title: `Manual Short (${istTime} IST)`,
          description: "",
          tags_json: "[]",
          category: String(category).slice(0, 80),
          privacy_status: privacy,
          auto_publish: false, // MANDATORY REVIEW: never auto-publish!
          video_storage_key: "",
          review_video_storage_key: "",
          timezone: cfg.timezone || env.DEFAULT_TIMEZONE || "Asia/Kolkata",
          scheduled_for: now,
          status: "scheduled",
          updated_at: now,
        };

        const existingRows = await sbFetch(
          env,
          `cloud_scheduled_jobs?idempotency_key=eq.${encodeURIComponent(idempotencyKey)}&limit=1`
        );
        let job = existingRows?.[0] || null;
        let duplicate = Boolean(job);
        if (!job) {
          const createdRows = await sbFetch(env, "cloud_scheduled_jobs?on_conflict=idempotency_key", {
            method: "POST",
            headers: { Prefer: "resolution=ignore-duplicates,return=representation" },
            body: JSON.stringify(payload),
          });
          job = createdRows?.[0] || payload;
        }

        let dispatched = false;
        let dispatchError = "";
        if (!duplicate) {
          try {
            await dispatchGitHubWorker(env, false, true);
            dispatched = true;
          } catch (err) {
            dispatchError = err instanceof Error ? err.message : String(err);
          }
        }

        return json(
          {
            ok: true,
            duplicate,
            job: normalizeReviewJob(job),
            dispatched,
            dispatch_error: dispatchError,
          },
          duplicate ? 200 : 202,
          request,
          env
        );
      }

      // ──────────────────────────────────────────────────────────────────
      // Protected Video Review & Approval Endpoints (STRICT ADMIN AUTH)
      // ──────────────────────────────────────────────────────────────────
      if (request.method === "GET" && path === "/api/review-queue") {
        const authErr = requireStrictReviewAdmin(request, env);
        if (authErr) return authErr;

        const [jobsRaw, runsRaw, cfgRaw] = await Promise.all([
          sbFetch(env, "cloud_scheduled_jobs?select=*&order=updated_at.desc&limit=100"),
          sbFetch(env, "cloud_job_runs?select=*&order=started_at.desc&limit=60"),
          sbFetch(env, "cloud_schedule_config?id=eq.daily&select=daily_time_local,timezone,privacy_status,enabled,auto_publish"),
        ]);
        const jobs = (jobsRaw || []).map(normalizeReviewJob);
        const sections = {
          generating: jobs.filter(
            (j) => j.job_type === "daily_short" && ["scheduled", "queued", "processing", "retry_pending"].includes(j.status)
          ),
          pending_review: jobs.filter((j) => j.status === "pending_review"),
          approved_uploading: jobs.filter(
            (j) =>
              (j.job_type === "review_upload" || j.job_type === "publish_project") &&
              ["approved", "queued", "processing", "uploading", "retry_pending", "failed"].includes(j.status) &&
              !j.youtube_video_id
          ),
          published: jobs.filter((j) => j.status === "completed" && Boolean(j.youtube_video_id)),
          rejected: jobs.filter((j) => ["rejected", "review_limit_reached"].includes(j.status)),
        };
        return json(
          {
            ok: true,
            mandatory_review: true,
            schedule: cfgRaw?.[0] || null,
            counts: {
              generating: sections.generating.length,
              pending_review: sections.pending_review.length,
              approved_uploading: sections.approved_uploading.length,
              published: sections.published.length,
              rejected: sections.rejected.length,
            },
            sections,
            runs: runsRaw || [],
          },
          200,
          request,
          env
        );
      }

      const reviewVideoMatch = path.match(/^\/api\/review\/([^/]+)\/video$/);
      if (request.method === "GET" && reviewVideoMatch) {
        const authErr = requireStrictReviewAdmin(request, env, true);
        if (authErr) return authErr;

        const jobId = decodeURIComponent(reviewVideoMatch[1]);
        if (!VALID_JOB_ID.test(jobId)) return json({ error: "Invalid job ID." }, 400, request, env);
        const rows = await sbFetch(
          env,
          `cloud_scheduled_jobs?id=eq.${encodeURIComponent(jobId)}&select=id,review_video_storage_key,video_storage_key,status&limit=1`
        );
        const job = rows?.[0];
        if (!job) return json({ error: "Review job not found." }, 404, request, env);
        const storageKey = job.review_video_storage_key || job.video_storage_key || "";
        if (!storageKey) return json({ error: "No stored MP4 for this job." }, 404, request, env);

        const streamed = await streamSupabaseRender(env, storageKey, request.headers.get("Range"));
        if (streamed.error) return json({ error: streamed.error }, streamed.status || 404, request, env);
        const hdrs = new Headers(streamed.headers);
        const cors = corsHeaders(request, env);
        Object.entries(cors).forEach(([k, v]) => hdrs.set(k, v));
        return new Response(streamed.body, { status: streamed.status, headers: hdrs });
      }

      const reviewApproveMatch = path.match(/^\/api\/review\/([^/]+)\/approve$/);
      if (request.method === "POST" && reviewApproveMatch) {
        const authErr = requireStrictReviewAdmin(request, env);
        if (authErr) return authErr;

        const jobId = decodeURIComponent(reviewApproveMatch[1]);
        if (!VALID_JOB_ID.test(jobId)) return json({ error: "Invalid job ID." }, 400, request, env);
        const body = await request.json().catch(() => ({}));

        const rows = await sbFetch(env, `cloud_scheduled_jobs?id=eq.${encodeURIComponent(jobId)}&limit=1`);
        const job = rows?.[0];
        if (!job) return json({ error: "Review job not found." }, 404, request, env);
        if (job.status !== "pending_review") {
          return json(
            { error: `Job cannot be approved from status '${job.status}'. Only pending_review videos can be approved.` },
            409,
            request,
            env
          );
        }
        if (job.rejection_reason) {
          return json({ error: "Rejected videos can never be uploaded to YouTube." }, 409, request, env);
        }
        const storageKey = String(job.review_video_storage_key || job.video_storage_key || "").trim();
        if (!storageKey) {
          return json({ error: "No persistent Supabase Storage MP4 is attached to this job." }, 400, request, env);
        }

        const now = new Date().toISOString();
        const finalTitle = (typeof body.title === "string" && body.title.trim() ? body.title.trim() : job.title || "Lapemint Short").slice(0, 95);
        const finalDesc = (typeof body.description === "string" ? body.description.trim() : job.description || `${finalTitle} #shorts`).slice(0, 4900);
        const finalTags = Array.isArray(body.tags)
          ? body.tags.map((t) => String(t).trim().replace(/^#/, "")).filter(Boolean).slice(0, 20)
          : parseJsonArray(job.tags_json);
        const finalPrivacy = VALID_PRIVACY.has(body.privacy_status)
          ? body.privacy_status
          : (VALID_PRIVACY.has(job.privacy_status) ? job.privacy_status : "public");

        // Atomic state transition prevents duplicate approvals from racing requests
        const updatedRows = await sbFetch(
          env,
          `cloud_scheduled_jobs?id=eq.${encodeURIComponent(jobId)}&status=eq.pending_review`,
          {
            method: "PATCH",
            headers: { Prefer: "return=representation" },
            body: JSON.stringify({
              status: "approved",
              title: finalTitle,
              description: finalDesc,
              tags_json: JSON.stringify(finalTags),
              privacy_status: finalPrivacy,
              reviewed_at: now,
              approved_at: now,
              auto_publish: true,
              updated_at: now,
            }),
          }
        );
        if (!Array.isArray(updatedRows) || updatedRows.length === 0) {
          return json({ error: "Job was already approved, rejected, or modified by another request." }, 409, request, env);
        }

        // Create EXACTLY ONE separate YouTube upload job (deterministic idempotency_key!)
        const uploadIdem = `review_upload:${jobId}`;
        const existingUpload = await sbFetch(
          env,
          `cloud_scheduled_jobs?idempotency_key=eq.${encodeURIComponent(uploadIdem)}&limit=1`
        );
        let uploadJob = existingUpload?.[0] || null;
        if (!uploadJob) {
          const uploadPayload = {
            id: makeId("job"),
            idempotency_key: uploadIdem,
            job_type: "review_upload",
            project_id: job.project_id || "",
            title: finalTitle,
            description: finalDesc,
            tags_json: JSON.stringify(finalTags),
            category: job.category || "Minecraft Mysteries",
            privacy_status: finalPrivacy,
            auto_publish: true,
            video_storage_key: storageKey,
            review_video_storage_key: storageKey,
            thumbnail_storage_key: job.thumbnail_storage_key || "",
            duration_sec: Number(job.duration_sec || 0),
            timezone: job.timezone || env.DEFAULT_TIMEZONE || "Asia/Kolkata",
            scheduled_for: now,
            status: "approved",
            parent_job_id: jobId,
            reviewed_at: now,
            approved_at: now,
            generated_at: job.generated_at || null,
            updated_at: now,
          };
          const createdRows = await sbFetch(env, "cloud_scheduled_jobs?on_conflict=idempotency_key", {
            method: "POST",
            headers: { Prefer: "resolution=ignore-duplicates,return=representation" },
            body: JSON.stringify(uploadPayload),
          });
          uploadJob = createdRows?.[0] || uploadPayload;
        }

        // Trigger cloud worker immediately in queue-only mode (never creates an extra manual job)
        let dispatched = false;
        let dispatchError = "";
        try {
          await dispatchGitHubWorker(env, false, true);
          dispatched = true;
        } catch (err) {
          dispatchError = err instanceof Error ? err.message : String(err);
        }

        return json(
          {
            ok: true,
            review_job: normalizeReviewJob(updatedRows[0]),
            upload_job: normalizeReviewJob(uploadJob),
            dispatched,
            dispatch_error: dispatchError,
          },
          200,
          request,
          env
        );
      }

      const reviewRejectMatch = path.match(/^\/api\/review\/([^/]+)\/reject$/);
      if (request.method === "POST" && reviewRejectMatch) {
        const authErr = requireStrictReviewAdmin(request, env);
        if (authErr) return authErr;

        const jobId = decodeURIComponent(reviewRejectMatch[1]);
        if (!VALID_JOB_ID.test(jobId)) return json({ error: "Invalid job ID." }, 400, request, env);
        const body = await request.json().catch(() => ({}));
        const reason = String(body.reason || "").trim().slice(0, 500) || "Rejected during video review";

        const rows = await sbFetch(env, `cloud_scheduled_jobs?id=eq.${encodeURIComponent(jobId)}&limit=1`);
        const job = rows?.[0];
        if (!job) return json({ error: "Review job not found." }, 404, request, env);
        if (job.status !== "pending_review") {
          return json(
            { error: `Job cannot be rejected from status '${job.status}'. Only pending_review videos can be rejected.` },
            409,
            request,
            env
          );
        }

        const now = new Date().toISOString();
        const nextCount = Number(job.replacement_count || 0) + 1;
        const maxRep = Number(job.max_replacements || 3);
        const rootId = job.parent_job_id || jobId;
        const prevTopics = parseJsonArray(job.previous_topics_json);
        if (job.title) prevTopics.push(`${job.title} (Rejected: ${reason.slice(0, 120)})`);
        const trimmedTopics = prevTopics.slice(-20);
        const limitReached = nextCount >= maxRep;
        const nextStatus = limitReached ? "review_limit_reached" : "rejected";

        const updatedRows = await sbFetch(
          env,
          `cloud_scheduled_jobs?id=eq.${encodeURIComponent(jobId)}&status=eq.pending_review`,
          {
            method: "PATCH",
            headers: { Prefer: "return=representation" },
            body: JSON.stringify({
              status: nextStatus,
              rejection_reason: reason,
              replacement_count: nextCount,
              previous_topics_json: JSON.stringify(trimmedTopics),
              reviewed_at: now,
              approved_at: null,
              auto_publish: false,
              updated_at: now,
            }),
          }
        );
        if (!Array.isArray(updatedRows) || updatedRows.length === 0) {
          return json({ error: "Job was already reviewed or modified by another request." }, 409, request, env);
        }

        let replacementJob = null;
        let dispatched = false;
        let dispatchError = "";
        if (!limitReached) {
          const regenPayload = {
            id: makeId("job"),
            idempotency_key: `regen:${rootId}:${nextCount}`,
            job_type: "daily_short",
            project_id: "",
            title: `Replacement #${nextCount} (${job.category || "Short"})`,
            description: "",
            tags_json: "[]",
            category: job.category || "Minecraft Mysteries",
            privacy_status: VALID_PRIVACY.has(job.privacy_status) ? job.privacy_status : "public",
            auto_publish: false,
            video_storage_key: "",
            review_video_storage_key: "",
            timezone: job.timezone || env.DEFAULT_TIMEZONE || "Asia/Kolkata",
            scheduled_for: now,
            status: "scheduled",
            parent_job_id: rootId,
            replacement_count: nextCount,
            max_replacements: maxRep,
            previous_topics_json: JSON.stringify(trimmedTopics),
            updated_at: now,
          };
          const createdRows = await sbFetch(env, "cloud_scheduled_jobs?on_conflict=idempotency_key", {
            method: "POST",
            headers: { Prefer: "resolution=ignore-duplicates,return=representation" },
            body: JSON.stringify(regenPayload),
          });
          replacementJob = createdRows?.[0] || regenPayload;
          try {
            await dispatchGitHubWorker(env, false, true);
            dispatched = true;
          } catch (err) {
            dispatchError = err instanceof Error ? err.message : String(err);
          }
        }

        return json(
          {
            ok: true,
            rejected_job: normalizeReviewJob(updatedRows[0]),
            replacement_job: normalizeReviewJob(replacementJob),
            limit_reached: limitReached,
            replacement_count: nextCount,
            max_replacements: maxRep,
            dispatched,
            dispatch_error: dispatchError,
          },
          200,
          request,
          env
        );
      }

      // Direct reject & permanently delete preview video (no replacement generation)
      const reviewDeleteMatch = path.match(/^\/api\/review\/([^/]+)(?:\/delete)?$/);
      if (
        reviewDeleteMatch &&
        (request.method === "DELETE" || (request.method === "POST" && path.endsWith("/delete")))
      ) {
        const authErr = requireStrictReviewAdmin(request, env);
        if (authErr) return authErr;

        const jobId = decodeURIComponent(reviewDeleteMatch[1]);
        if (!VALID_JOB_ID.test(jobId)) return json({ error: "Invalid job ID." }, 400, request, env);

        const rows = await sbFetch(env, `cloud_scheduled_jobs?id=eq.${encodeURIComponent(jobId)}&limit=1`);
        const job = rows?.[0];
        if (!job) return json({ error: "Review job not found." }, 404, request, env);

        if (job.status === "completed" || job.youtube_video_id) {
          return json(
            { error: "Cannot delete a video that has already been published to YouTube." },
            409,
            request,
            env
          );
        }
        if (job.status === "uploading") {
          return json(
            { error: "Cannot delete a job while it is actively uploading to YouTube." },
            409,
            request,
            env
          );
        }

        // Remove rendered MP4 + thumbnail from private Supabase Storage bucket (renders/* only)
        const keysToDelete = Array.from(
          new Set(
            [job.review_video_storage_key, job.video_storage_key, job.thumbnail_storage_key]
              .map((k) => String(k || "").trim().replace(/^\/+/, ""))
              .filter((k) => k && k.startsWith("renders/") && !k.includes(".."))
          )
        );
        if (keysToDelete.length > 0) {
          try {
            await sbStorageDelete(env, keysToDelete);
          } catch (_err) {
            // Proceed to remove DB row even if storage object was already gone
          }
        }

        // Clean up run history (best-effort) and delete the job row
        try {
          await sbFetch(env, `cloud_job_runs?job_id=eq.${encodeURIComponent(jobId)}`, { method: "DELETE" });
        } catch (_err) {
          // ignore
        }
        await sbFetch(env, `cloud_scheduled_jobs?id=eq.${encodeURIComponent(jobId)}`, { method: "DELETE" });

        return json(
          {
            ok: true,
            deleted_job_id: jobId,
            deleted_storage_keys: keysToDelete,
          },
          200,
          request,
          env
        );
      }

      const reviewDetailMatch = path.match(/^\/api\/review\/([^/]+)$/);
      if (request.method === "GET" && reviewDetailMatch) {
        const authErr = requireStrictReviewAdmin(request, env);
        if (authErr) return authErr;

        const jobId = decodeURIComponent(reviewDetailMatch[1]);
        if (!VALID_JOB_ID.test(jobId)) return json({ error: "Invalid job ID." }, 400, request, env);
        const [rows, runs] = await Promise.all([
          sbFetch(env, `cloud_scheduled_jobs?id=eq.${encodeURIComponent(jobId)}&limit=1`),
          sbFetch(env, `cloud_job_runs?job_id=eq.${encodeURIComponent(jobId)}&order=started_at.desc&limit=20`),
        ]);
        if (!rows || rows.length === 0) return json({ error: "Review job not found." }, 404, request, env);
        return json({ ok: true, job: normalizeReviewJob(rows[0]), runs: runs || [] }, 200, request, env);
      }

      // ──────────────────────────────────────────────────────────────────
      // Protected Google Drive Parkour Background Library
      // Direct resumable browser -> Google Drive transfer (supports 600 MB-1.2 GB+)
      // ──────────────────────────────────────────────────────────────────
      if (request.method === "GET" && path === "/api/parkour-library") {
        const authErr = requireStrictReviewAdmin(request, env);
        if (authErr) return authErr;

        let tablesReady = true;
        let videos = [];
        let rotationState = null;
        try {
          videos = (await sbFetch(env, "cloud_parkour_videos?select=*&order=created_at.desc")) || [];
        } catch (_err) {
          tablesReady = false;
        }
        try {
          const rotRows = await sbFetch(env, "gameplay_rotation_state?id=eq.default&select=*&limit=1");
          if (Array.isArray(rotRows) && rotRows[0]) {
            const rr = rotRows[0];
            const queueIds = parseJsonArray(rr.queue_json);
            const usedIds = parseJsonArray(rr.used_ids_json);
            rotationState = {
              cycle_number: Number(rr.cycle_number || 1),
              remaining_in_cycle: queueIds.length,
              used_count: usedIds.length,
              last_gameplay_id: String(rr.last_gameplay_id || ""),
              queue_ids: queueIds,
              used_ids: usedIds,
              last_sync_at: rr.last_sync_at || null,
              last_sync_status: String(rr.last_sync_status || ""),
              last_sync_error: String(rr.last_sync_error || ""),
              last_sync_total: Number(rr.last_sync_total || 0),
            };
          }
        } catch (_err) {
          rotationState = null;
        }

        const driveStatus = await isDriveFullyConfigured(env);
        return json(
          {
            ok: true,
            tables_ready: tablesReady,
            drive_configured: driveStatus.ok,
            drive_client_configured: driveClientConfigured(env),
            drive_missing_secrets: driveStatus.missing,
            drive_token_source: driveStatus.source,
            drive_folder_name: DRIVE_FOLDER_NAME,
            videos,
            rotation_state: rotationState,
          },
          200,
          request,
          env
        );
      }

      if (request.method === "GET" && path === "/api/parkour-library/oauth/start") {
        const authErr = requireStrictReviewAdmin(request, env);
        if (authErr) return authErr;
        if (!driveClientConfigured(env)) {
          return json(
            { error: "GOOGLE_DRIVE_CLIENT_ID / GOOGLE_DRIVE_CLIENT_SECRET are not set on the Cloudflare Worker." },
            503,
            request,
            env
          );
        }
        const ts = String(Date.now());
        const state = await signDriveOAuthState(env, ts);
        const redirectUri = `${url.origin}/api/connectors/youtube/oauth/callback`;
        const params = new URLSearchParams({
          client_id: env.GOOGLE_DRIVE_CLIENT_ID.trim(),
          redirect_uri: redirectUri,
          response_type: "code",
          scope: "https://www.googleapis.com/auth/drive.file",
          access_type: "offline",
          prompt: "consent",
          include_granted_scopes: "true",
          state,
        });
        return json(
          { ok: true, auth_url: `https://accounts.google.com/o/oauth2/v2/auth?${params.toString()}` },
          200,
          request,
          env
        );
      }

      if (request.method === "POST" && path === "/api/parkour-library/sync") {
        const authErr = requireStrictReviewAdmin(request, env);
        if (authErr) return authErr;

        const token = await getDriveAccessToken(env);
        const folderId = await ensureDriveFolder(token);
        const driveFiles = await listDriveVideos(token, folderId);

        const existingRows = (await sbFetch(env, "cloud_parkour_videos?select=id,drive_file_id,is_active")) || [];
        const existingByDriveId = new Map(existingRows.map((r) => [r.drive_file_id, r]));
        const liveDriveIds = new Set(driveFiles.map((f) => String(f.id)));

        let synced = 0;
        for (const item of driveFiles) {
          const prev = existingByDriveId.get(String(item.id));
          const row = await driveItemToRow(item, prev ? Boolean(prev.is_active) : true);
          await sbFetch(env, "cloud_parkour_videos?on_conflict=drive_file_id", {
            method: "POST",
            headers: { Prefer: "resolution=merge-duplicates,return=minimal" },
            body: JSON.stringify(row),
          });
          synced += 1;
        }

        let removed = 0;
        for (const prev of existingRows) {
          if (!liveDriveIds.has(prev.drive_file_id)) {
            await sbFetch(env, `cloud_parkour_videos?id=eq.${encodeURIComponent(prev.id)}`, { method: "DELETE" });
            removed += 1;
          }
        }

        const updated = (await sbFetch(env, "cloud_parkour_videos?select=*&order=created_at.desc")) || [];
        return json({ ok: true, synced, removed, videos: updated }, 200, request, env);
      }

      if (request.method === "POST" && path === "/api/parkour-library/upload-session") {
        const authErr = requireStrictReviewAdmin(request, env);
        if (authErr) return authErr;

        const body = await request.json().catch(() => ({}));
        const rawName = String(body.name || "").split(/[/\\]/).pop() || "";
        const ext = getExt(rawName);
        const size = Number(body.size || 0);
        const mime = String(body.mime_type || "").startsWith("video/") ? body.mime_type : "video/mp4";
        if (!rawName || !SUPPORTED_VIDEO_EXT.has(ext)) {
          return json(
            { error: "Unsupported video type. Allowed: .mp4, .mov, .mkv, .webm, .avi." },
            400,
            request,
            env
          );
        }
        if (!Number.isFinite(size) || size <= 0) {
          return json({ error: "Selected video file is empty." }, 400, request, env);
        }

        const token = await getDriveAccessToken(env);
        const folderId = await ensureDriveFolder(token);
        const existingDrive = await listDriveVideos(token, folderId);
        const dup = existingDrive.find(
          (item) => String(item.name || "") === rawName && Number(item.size || 0) === size
        );
        if (dup) {
          const row = await driveItemToRow(dup, true);
          await sbFetch(env, "cloud_parkour_videos?on_conflict=drive_file_id", {
            method: "POST",
            headers: { Prefer: "resolution=merge-duplicates,return=minimal" },
            body: JSON.stringify(row),
          });
          return json({ duplicate: true, existing: row, folder_name: DRIVE_FOLDER_NAME }, 200, request, env);
        }

        const origin = (request.headers.get("Origin") || "https://lapemint.pages.dev").replace(/\/+$/, "");
        const initRes = await fetch(
          `${DRIVE_UPLOAD_API}/files?uploadType=resumable&fields=${encodeURIComponent("id,name,size,mimeType,createdTime,webViewLink")}`,
          {
            method: "POST",
            headers: {
              Authorization: `Bearer ${token}`,
              "Content-Type": "application/json; charset=UTF-8",
              "X-Upload-Content-Type": mime,
              "X-Upload-Content-Length": String(size),
              Origin: origin,
            },
            body: JSON.stringify({ name: rawName, mimeType: mime, parents: [folderId] }),
          }
        );
        if (!initRes.ok) {
          const txt = await initRes.text();
          return json(
            { error: `Google Drive upload session HTTP ${initRes.status}: ${txt.slice(0, 200)}` },
            initRes.status,
            request,
            env
          );
        }
        const location = initRes.headers.get("Location") || "";
        if (!location) {
          return json({ error: "Google Drive did not return a resumable upload session URL." }, 502, request, env);
        }
        validateDriveUploadUrl(location);
        return json({ duplicate: false, upload_url: location, folder_name: DRIVE_FOLDER_NAME }, 200, request, env);
      }

      if (request.method === "POST" && path === "/api/parkour-library/upload-status") {
        const authErr = requireStrictReviewAdmin(request, env);
        if (authErr) return authErr;

        const body = await request.json().catch(() => ({}));
        const uploadUrl = validateDriveUploadUrl(String(body.upload_url || ""));
        const totalSize = Number(body.size || 0);
        if (!Number.isFinite(totalSize) || totalSize <= 0) {
          return json({ error: "Invalid video size." }, 400, request, env);
        }
        const res = await fetch(uploadUrl, {
          method: "PUT",
          headers: {
            "Content-Range": `bytes */${totalSize}`,
            "Content-Length": "0",
          },
        });
        if (res.status === 200 || res.status === 201) {
          const done = await res.json().catch(() => ({}));
          return json({ status: res.status, offset: totalSize, file_id: done.id || "" }, 200, request, env);
        }
        if (res.status === 308) {
          const rng = res.headers.get("Range") || "";
          const m = rng.match(/bytes=0-(\d+)/i);
          return json({ status: 308, offset: m ? Number(m[1]) + 1 : 0 }, 200, request, env);
        }
        if (res.status === 404 || res.status === 410) {
          return json({ error: "Google Drive upload session expired. Restart the upload." }, 410, request, env);
        }
        return json({ error: `Unexpected Google Drive upload status HTTP ${res.status}.` }, 502, request, env);
      }

      if (request.method === "POST" && path === "/api/parkour-library/upload-complete") {
        const authErr = requireStrictReviewAdmin(request, env);
        if (authErr) return authErr;

        const body = await request.json().catch(() => ({}));
        const fileId = String(body.file_id || "").trim();
        if (!VALID_DRIVE_ID.test(fileId)) {
          return json({ error: "Invalid Google Drive file ID." }, 400, request, env);
        }
        const token = await getDriveAccessToken(env);
        const folderId = await ensureDriveFolder(token);
        const fields = "id,name,size,mimeType,createdTime,modifiedTime,md5Checksum,webViewLink,thumbnailLink,parents,videoMediaMetadata";
        const metaRes = await fetch(`${DRIVE_API}/files/${encodeURIComponent(fileId)}?fields=${encodeURIComponent(fields)}`, {
          headers: { Authorization: `Bearer ${token}` },
        });
        if (!metaRes.ok) {
          return json({ error: `Could not verify uploaded Drive file (HTTP ${metaRes.status}).` }, 400, request, env);
        }
        const item = await metaRes.json();
        if (!String(item.mimeType || "").startsWith("video/")) {
          return json({ error: "Uploaded Google Drive file is not a video." }, 400, request, env);
        }
        if (!Array.isArray(item.parents) || !item.parents.includes(folderId)) {
          return json({ error: `Uploaded file is not inside ${DRIVE_FOLDER_NAME}.` }, 400, request, env);
        }
        const row = await driveItemToRow(item, true);
        const saved = await sbFetch(env, "cloud_parkour_videos?on_conflict=drive_file_id", {
          method: "POST",
          headers: { Prefer: "resolution=merge-duplicates,return=representation" },
          body: JSON.stringify(row),
        });
        return json({ ok: true, video: saved?.[0] || row }, 201, request, env);
      }

      const parkourPreviewMatch = path.match(/^\/api\/parkour-library\/([^/]+)\/preview$/);
      if (request.method === "GET" && parkourPreviewMatch) {
        const authErr = requireStrictReviewAdmin(request, env, true);
        if (authErr) return authErr;

        const id = decodeURIComponent(parkourPreviewMatch[1]);
        const rows = await sbFetch(env, `cloud_parkour_videos?id=eq.${encodeURIComponent(id)}&limit=1`);
        const video = rows?.[0];
        if (!video) return json({ error: "Parkour video not found." }, 404, request, env);

        const token = await getDriveAccessToken(env);
        const rangeHeader = request.headers.get("Range");
        const upstreamHeaders = { Authorization: `Bearer ${token}` };
        if (rangeHeader) upstreamHeaders.Range = rangeHeader;
        const driveRes = await fetch(
          `${DRIVE_API}/files/${encodeURIComponent(video.drive_file_id)}?alt=media`,
          { headers: upstreamHeaders }
        );
        if (!driveRes.ok && driveRes.status !== 206) {
          return json({ error: `Google Drive stream HTTP ${driveRes.status}` }, driveRes.status, request, env);
        }
        const outHeaders = new Headers();
        outHeaders.set("Content-Type", driveRes.headers.get("Content-Type") || video.mime_type || "video/mp4");
        outHeaders.set("Accept-Ranges", "bytes");
        for (const h of ["Content-Length", "Content-Range"]) {
          const v = driveRes.headers.get(h);
          if (v) outHeaders.set(h, v);
        }
        for (const [k, v] of Object.entries(corsHeaders(request, env))) {
          outHeaders.set(k, v);
        }
        return new Response(driveRes.body, { status: driveRes.status, headers: outHeaders });
      }

      const parkourItemMatch = path.match(/^\/api\/parkour-library\/([^/]+)$/);
      if (request.method === "PATCH" && parkourItemMatch) {
        const authErr = requireStrictReviewAdmin(request, env);
        if (authErr) return authErr;

        const id = decodeURIComponent(parkourItemMatch[1]);
        const rows = await sbFetch(env, `cloud_parkour_videos?id=eq.${encodeURIComponent(id)}&limit=1`);
        const video = rows?.[0];
        if (!video) return json({ error: "Parkour video not found." }, 404, request, env);

        const body = await request.json().catch(() => ({}));
        const patch = { updated_at: new Date().toISOString() };
        if (typeof body.title === "string" && body.title.trim()) {
          const cleanTitle = body.title.trim().split(/[/\\]/).pop().slice(0, 160);
          const ds = await isDriveFullyConfigured(env);
          if (ds.ok) {
            const token = await getDriveAccessToken(env);
            const renRes = await fetch(`${DRIVE_API}/files/${encodeURIComponent(video.drive_file_id)}`, {
              method: "PATCH",
              headers: {
                Authorization: `Bearer ${token}`,
                "Content-Type": "application/json",
              },
              body: JSON.stringify({ name: cleanTitle }),
            });
            if (!renRes.ok) {
              return json({ error: `Google Drive rename failed (HTTP ${renRes.status}).` }, renRes.status, request, env);
            }
          }
          patch.title = cleanTitle;
        }
        if (typeof body.is_active === "boolean") {
          patch.is_active = body.is_active;
        }
        const updated = await sbFetch(env, `cloud_parkour_videos?id=eq.${encodeURIComponent(id)}`, {
          method: "PATCH",
          headers: { Prefer: "return=representation" },
          body: JSON.stringify(patch),
        });
        return json({ ok: true, video: updated?.[0] || { ...video, ...patch } }, 200, request, env);
      }

      if (request.method === "DELETE" && parkourItemMatch) {
        const authErr = requireStrictReviewAdmin(request, env);
        if (authErr) return authErr;

        const id = decodeURIComponent(parkourItemMatch[1]);
        const rows = await sbFetch(env, `cloud_parkour_videos?id=eq.${encodeURIComponent(id)}&limit=1`);
        const video = rows?.[0];
        if (!video) return json({ error: "Parkour video not found." }, 404, request, env);

        let driveDeleted = false;
        const ds = await isDriveFullyConfigured(env);
        if (ds.ok) {
          const token = await getDriveAccessToken(env);
          const delRes = await fetch(`${DRIVE_API}/files/${encodeURIComponent(video.drive_file_id)}`, {
            method: "DELETE",
            headers: { Authorization: `Bearer ${token}` },
          });
          if (delRes.ok || delRes.status === 404) {
            driveDeleted = true;
          } else {
            return json({ error: `Google Drive delete failed (HTTP ${delRes.status}).` }, delRes.status, request, env);
          }
        }
        await sbFetch(env, `cloud_parkour_videos?id=eq.${encodeURIComponent(id)}`, { method: "DELETE" });
        return json({ ok: true, deleted_id: id, drive_deleted: driveDeleted }, 200, request, env);
      }

      // ──────────────────────────────────────────────────────────────────
      // Protected Dashboard Gemini API Key Management (service_role only)
      // ──────────────────────────────────────────────────────────────────
      if (request.method === "GET" && path === "/api/ai/gemini-key/status") {
        const authErr = requireStrictReviewAdmin(request, env);
        if (authErr) return authErr;

        let tableReady = true;
        let row = null;
        try {
          const rows = await sbFetch(env, "cloud_ai_keys?id=eq.gemini&select=id,key_hint,updated_at&limit=1");
          row = rows?.[0] || null;
        } catch (_err) {
          tableReady = false;
        }
        return json(
          {
            ok: true,
            table_ready: tableReady,
            override_active: Boolean(row && row.key_hint),
            source: row && row.key_hint ? "dashboard_override" : "github_secret",
            key_hint: row?.key_hint || "",
            updated_at: row?.updated_at || null,
          },
          200,
          request,
          env
        );
      }

      if (request.method === "POST" && path === "/api/ai/gemini-key") {
        const authErr = requireStrictReviewAdmin(request, env);
        if (authErr) return authErr;

        const body = await request.json().catch(() => ({}));
        const apiKey = String(body.api_key || "").trim();
        const testFirst = body.test_first !== false;
        if (apiKey.length < 20 || /\s/.test(apiKey)) {
          return json({ error: "Please enter a valid Gemini API key (no spaces, at least 20 characters)." }, 400, request, env);
        }

        let modelCount = 0;
        if (testFirst) {
          try {
            const tr = await fetch(
              `https://generativelanguage.googleapis.com/v1beta/models?key=${encodeURIComponent(apiKey)}`,
              { method: "GET" }
            );
            if (!tr.ok) {
              return json(
                { error: `Google Gemini rejected this key (HTTP ${tr.status}). Key was NOT saved.` },
                400,
                request,
                env
              );
            }
            const tdata = await tr.json().catch(() => ({}));
            modelCount = Array.isArray(tdata?.models) ? tdata.models.length : 0;
          } catch (err) {
            return json(
              { error: `Could not reach Google Gemini to verify key: ${err instanceof Error ? err.message : String(err)}` },
              502,
              request,
              env
            );
          }
        }

        const keyHint = `••••${apiKey.slice(-4)}`;
        const now = new Date().toISOString();
        await sbFetch(env, "cloud_ai_keys?on_conflict=id", {
          method: "POST",
          headers: { Prefer: "resolution=merge-duplicates,return=minimal" },
          body: JSON.stringify({
            id: "gemini",
            api_key: apiKey,
            key_hint: keyHint,
            updated_at: now,
          }),
        });

        return json(
          {
            ok: true,
            source: "dashboard_override",
            key_hint: keyHint,
            models_visible: modelCount,
            updated_at: now,
          },
          200,
          request,
          env
        );
      }

      if (request.method === "DELETE" && path === "/api/ai/gemini-key") {
        const authErr = requireStrictReviewAdmin(request, env);
        if (authErr) return authErr;

        await sbFetch(env, "cloud_ai_keys?id=eq.gemini", { method: "DELETE" });
        return json({ ok: true, source: "github_secret", key_hint: "" }, 200, request, env);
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
