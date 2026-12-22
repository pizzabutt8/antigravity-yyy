const BASE = ((import.meta as any).env?.VITE_API_BASE_URL || '').replace(/\/+$/, '');
const ADMIN_TOKEN_KEY = 'lapemint_admin_token';

export function getAdminToken(): string {
  try {
    const s = sessionStorage.getItem(ADMIN_TOKEN_KEY) || '';
    if (s) return s;
    const l = localStorage.getItem(ADMIN_TOKEN_KEY) || '';
    if (l) {
      sessionStorage.setItem(ADMIN_TOKEN_KEY, l);
      return l;
    }
    return '';
  } catch {
    return '';
  }
}

export function setAdminToken(token: string): void {
  try {
    const clean = token.trim();
    if (clean) {
      sessionStorage.setItem(ADMIN_TOKEN_KEY, clean);
      localStorage.setItem(ADMIN_TOKEN_KEY, clean);
    } else {
      sessionStorage.removeItem(ADMIN_TOKEN_KEY);
      localStorage.removeItem(ADMIN_TOKEN_KEY);
    }
  } catch {
    // ignore storage errors
  }
}

function authHeaders(extra?: HeadersInit): HeadersInit {
  const token = getAdminToken();
  const base: Record<string, string> = {};
  if (token) base.Authorization = `Bearer ${token}`;
  if (!extra) return base;
  return { ...base, ...(extra as Record<string, string>) };
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    ...init,
    headers: authHeaders(init?.headers),
  });
  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      msg = body.detail || body.error || msg;
    } catch {
      // ignore
    }
    const err = new Error(msg) as Error & { status?: number };
    err.status = res.status;
    throw err;
  }
  return res.json();
}

export const api = {
  getState: () => req<any>('/api/studio/state'),
  updateSettings: (data: Record<string, any>) =>
    req('/api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) }),

  runPipeline: (category?: string, custom_topic = '', auto_publish = false) =>
    req<any>('/api/pipeline/run', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ category, custom_topic, auto_publish }),
    }),
  cancelAllTasks: () => req<any>('/api/pipeline/cancel-all', { method: 'POST' }),
  toggleAutoMode: (enabled: boolean) =>
    req<any>('/api/pipeline/auto-mode', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled }),
    }),
  approveProject: (id: string) => req(`/api/projects/${id}/approve`, { method: 'POST' }),
  rejectProject: (id: string, reason = 'Rejected manually by Admin') =>
    req(`/api/projects/${id}/reject`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ reason }),
    }),
  publishProject: (
    id: string,
    payload:
      | string
      | {
          mode?: 'auto' | 'public' | 'scheduled';
          privacy_status?: string;
          publish_at_iso?: string | null;
          title?: string;
          description?: string;
          tags?: string[];
          force_reanalyze?: boolean;
        } = { mode: 'auto' }
  ) =>
    req<any>(`/api/projects/${id}/publish`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(
        typeof payload === 'string' ? { mode: payload, privacy_status: payload } : payload
      ),
    }),
  getAtlasAudienceWindows: (refresh = false) =>
    req<any>(`/api/atlas/audience-windows?refresh=${refresh ? 'true' : 'false'}`),
  atlasAnalyzeProject: (id: string) =>
    req<any>(`/api/projects/${id}/atlas-analyze`, { method: 'POST' }),
  setProjectSpeed: (id: string, speed: number) =>
    req<{ ok: boolean; project_id: string; video_speed: number; duration_sec: number }>(`/api/projects/${id}/speed`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ speed }),
    }),

  // Connectors
  getConnectors: () => req<{ connectors: any[]; templates: any[] }>('/api/connectors'),
  getAIProviders: () => req<{ providers: any[] }>('/api/ai/providers'),
  getAIProviderModels: (providerId: string) =>
    req<{ models: Array<{ id: string; supports_vision: boolean | null; pricing: { prompt: number; completion: number } | null }> }>(
      `/api/ai/providers/${providerId}/models`
    ),
  updateAIProvider: (providerId: string, payload: Record<string, any>) =>
    req<{ provider: any }>(`/api/ai/providers/${providerId}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  testAIProvider: (providerId: string) =>
    req<{ ok: boolean; provider: string; model: string; response: string }>(
      `/api/ai/providers/${providerId}/test`,
      { method: 'POST' }
    ),
  getAIUsage: (days = 7) => req<{ days: number; events: any[] }>(`/api/ai/usage?days=${days}`),
  autoDetect: () => req<any>('/api/connectors/autodetect', { method: 'POST' }),
  saveConnector: (id: string, config?: Record<string, any>, secrets?: Record<string, string>) =>
    req(`/api/connectors/${id}/save`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ config, secrets }),
    }),
  testConnector: (id: string) => req<any>(`/api/connectors/${id}/test`, { method: 'POST' }),
  addCustomConnector: (payload: Record<string, any>) =>
    req('/api/connectors/custom', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  deleteCustomConnector: (id: string) => req(`/api/connectors/custom/${id}`, { method: 'DELETE' }),
  startYoutubeOAuth: () => req<{ auth_url: string }>('/api/connectors/youtube/oauth/start'),
  startYoutubeLoopbackOAuth: () => req<any>('/api/connectors/youtube/oauth/loopback', { method: 'POST' }),
  exchangeYoutubeOAuthManual: (callback_url_or_code: string) =>
    req<any>('/api/connectors/youtube/oauth/exchange', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ callback_url_or_code }),
    }),
  youtubeAuth: (payload: { mode: 'signin' | 'signup'; email: string; password: string; channel_url?: string }) =>
    req<{ ok: boolean; connector: any }>('/api/connectors/youtube/auth', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  youtubeSignout: () => req('/api/connectors/youtube/signout', { method: 'POST' }),
  getYoutubeVideos: (max_results = 50) => req<any>(`/api/youtube/videos?max_results=${max_results}`),
  editYoutubeVideo: (videoId: string, payload: { title: string; description: string; tags: string[]; privacy_status: string }) =>
    req<any>(`/api/youtube/videos/${videoId}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  deleteYoutubeVideo: (videoId: string) => req<any>(`/api/youtube/videos/${videoId}`, { method: 'DELETE' }),
  runKairoAnalyze: () => req<any>('/api/kairo/analyze', { method: 'POST' }),
  getKairoDirectives: () => req<{ directives: any }>('/api/kairo/directives'),
  uploadYoutubeClientJson: (file: File) => {
    const fd = new FormData();
    fd.append('file', file);
    return req('/api/connectors/youtube/oauth/upload-json', { method: 'POST', body: fd });
  },
  vidiqAuth: (payload: { mode: 'signin' | 'signup'; email: string; password: string; channel_url?: string; display_name?: string }) =>
    req<{ ok: boolean; connector: any }>('/api/connectors/vidiq/auth', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  vidiqSignout: () => req('/api/connectors/vidiq/signout', { method: 'POST' }),
  elevenlabsAuth: (payload: { mode: 'signin' | 'signup'; email: string; password: string; free_voice?: string }) =>
    req<{ ok: boolean; connector: any }>('/api/connectors/elevenlabs/auth', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  elevenlabsSignout: () => req('/api/connectors/elevenlabs/signout', { method: 'POST' }),
  scanLocalhostPorts: () => req<{ services: any[] }>('/api/connectors/localhost/scan', { method: 'POST' }),

  // Credit-Free VidIQ Analytics, Keywords, Ideas & Direct Upload
  getVidiqDashboard: () => req<any>('/api/vidiq/dashboard'),
  researchVidiqKeywords: (q: string) => req<{ seed: string; keywords: any[] }>(`/api/vidiq/keywords?q=${encodeURIComponent(q)}`),
  getVidiqDailyIdeas: (category = 'Minecraft Mysteries') =>
    req<{ ideas: any[] }>('/api/vidiq/daily-ideas', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ category, count: 5 }),
    }),
  uploadDirectToYoutube: (formData: FormData) =>
    req<any>('/api/vidiq/upload', { method: 'POST', body: formData }),

  // Image Packs
  getPacks: () => req<any>('/api/image-packs'),
  getImages: (params: { pack_id?: string; emotion?: string; q?: string; role?: string; mc_category?: string; limit?: number }) => {
    const qs = new URLSearchParams();
    if (params.pack_id) qs.set('pack_id', params.pack_id);
    if (params.emotion) qs.set('emotion', params.emotion);
    if (params.q) qs.set('q', params.q);
    if (params.role) qs.set('role', params.role);
    if (params.mc_category) qs.set('mc_category', params.mc_category);
    qs.set('limit', String(params.limit || 120));
    return req<{ images: any[] }>(`/api/image-packs/images?${qs.toString()}`);
  },
  identifyAndDownloadMC: (text_or_words: string) =>
    req<{ subjects: any[]; present_in_pack: any[]; downloaded: any[] }>('/api/image-packs/identify-download', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text_or_words }),
    }),
  linkImageFolder: (folder_path: string, pack_name = '') =>
    req('/api/image-packs/link-folder', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ folder_path, pack_name }),
    }),
  uploadImagePack: (formData: FormData) =>
    req('/api/image-packs/upload', { method: 'POST', body: formData }),
  analyzeImages: (pack_id = '', max_items = 120, force_vision = false) =>
    req<any>('/api/image-packs/analyze', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pack_id, max_items, force_vision }),
    }),

  // Gameplay
  getGameplay: () => req<{ items: any[]; drive_status: { connected: boolean; error?: string } }>('/api/gameplay'),
  uploadGameplay: (formData: FormData) =>
    req('/api/gameplay/upload', { method: 'POST', body: formData }),
  createGameplayUploadSession: (payload: { name: string; size: number; mime_type: string }) =>
    req<{ duplicate: boolean; upload_url?: string; existing?: any }>('/api/gameplay/upload-session', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  getGameplayUploadStatus: (upload_url: string, size: number) =>
    req<{ status: number; offset: number; file_id?: string }>('/api/gameplay/upload-status', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ upload_url, size }),
    }),
  completeGameplayUpload: (file_id: string) =>
    req<any>('/api/gameplay/upload-complete', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ file_id }),
    }),
  renameGameplay: (id: string, title: string) =>
    req<any>(`/api/gameplay/${id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title }),
    }),
  selectGameplay: (gameplay_id: string | null) =>
    req<{ ok: boolean; gameplay_id: string | null }>('/api/gameplay/select', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ gameplay_id }),
    }),
  linkGameplayFolder: (folder_path: string) =>
    req<{ added: number; items: any[] }>('/api/gameplay/link-folder', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ folder_path }),
    }),
  deleteGameplay: (id: string) => req(`/api/gameplay/${id}`, { method: 'DELETE' }),

  // Channels & Research
  getChannels: () => req<any>('/api/channels'),
  analyzeChannel: (role: 'mine' | 'example', url_or_handle = '') =>
    req<any>('/api/channels/analyze', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ role, url_or_handle }),
    }),
  researchTopics: (category: string, count = 5) =>
    req<{ topics: any[] }>('/api/channels/research-topics', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ category, count }),
    }),

  // Schedule & Cloud Scheduler Queue
  getSchedule: () => req<any>('/api/schedule'),
  saveSchedule: (data: Record<string, any>) =>
    req<any>('/api/schedule', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    }),
  getCloudJobs: (limit = 50) =>
    req<{ backend: string; timezone: string; jobs: any[]; runs: any[] }>(`/api/cloud-jobs?limit=${limit}`),
  scheduleProjectCloudJob: (payload: {
    project_id: string;
    scheduled_for_local: string;
    timezone?: string;
    privacy_status?: string;
    auto_publish?: boolean;
    title?: string;
    description?: string;
    tags?: string[];
  }) =>
    req<any>('/api/cloud-jobs/schedule-project', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  retryCloudJob: (jobId: string) => req<any>(`/api/cloud-jobs/${jobId}/retry`, { method: 'POST' }),
  cancelCloudJob: (jobId: string) => req<any>(`/api/cloud-jobs/${jobId}/cancel`, { method: 'POST' }),
  runDueCloudJobs: () => req<any>('/api/cloud-jobs/run-due', { method: 'POST' }),

  // Persistent Cloud Image Pack Library (Supabase Storage bucket: studio-state)
  getCloudImagePacks: () =>
    req<{
      bucket: string;
      storage_prefix: string;
      tables_ready: boolean;
      packs: any[];
      legacy_packs: any[];
      legacy_image_count: number;
    }>('/api/cloud-image-packs'),
  createCloudImagePack: (data: { name: string; description?: string; category?: string }) =>
    req<any>('/api/cloud-image-packs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    }),
  updateCloudImagePack: (
    packId: string,
    data: { name?: string; description?: string; category?: string; enabled?: boolean }
  ) =>
    req<any>(`/api/cloud-image-packs/${encodeURIComponent(packId)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    }),
  deleteCloudImagePack: (packId: string) =>
    req<any>(`/api/cloud-image-packs/${encodeURIComponent(packId)}`, { method: 'DELETE' }),
  uploadCloudImageFile: (
    packId: string,
    file: File,
    onProgress?: (pct: number) => void
  ): Promise<any> =>
    new Promise((resolve, reject) => {
      const fd = new FormData();
      fd.append('file', file);
      const xhr = new XMLHttpRequest();
      xhr.open('POST', `${BASE}/api/cloud-image-packs/${encodeURIComponent(packId)}/upload`);
      const token = getAdminToken();
      if (token) xhr.setRequestHeader('Authorization', `Bearer ${token}`);
      xhr.upload.onprogress = (ev) => {
        if (ev.lengthComputable && onProgress) {
          onProgress(Math.round((ev.loaded / ev.total) * 100));
        }
      };
      xhr.onload = () => {
        let body: any = {};
        try {
          body = xhr.responseText ? JSON.parse(xhr.responseText) : {};
        } catch {
          body = {};
        }
        if (xhr.status >= 200 && xhr.status < 300) {
          resolve(body);
        } else {
          const err = new Error(body.error || `Upload failed (HTTP ${xhr.status})`) as Error & { status?: number };
          err.status = xhr.status;
          reject(err);
        }
      };
      xhr.onerror = () => reject(new Error('Network error during image upload.'));
      xhr.send(fd);
    }),
  deleteCloudImageAsset: (packId: string, imageId: string) =>
    req<any>(
      `/api/cloud-image-packs/${encodeURIComponent(packId)}/images/${encodeURIComponent(imageId)}`,
      { method: 'DELETE' }
    ),
  cloudImagePreviewUrl: (storageKey: string) =>
    `${BASE}/api/cloud-image-packs/file?key=${encodeURIComponent(storageKey)}`,

  // Protected Google Drive Parkour Background Library (direct resumable browser -> Drive uploads)
  getParkourLibrary: () =>
    req<{
      ok: boolean;
      tables_ready: boolean;
      drive_configured: boolean;
      drive_client_configured?: boolean;
      drive_missing_secrets?: string[];
      drive_token_source?: string;
      drive_folder_name: string;
      drive_error?: string;
      videos: any[];
      rotation_state: {
        cycle_number: number;
        remaining_in_cycle: number;
        used_count: number;
        last_gameplay_id: string;
        queue_ids: string[];
        used_ids: string[];
      } | null;
    }>('/api/parkour-library'),
  startParkourDriveOAuth: () =>
    req<{ ok: boolean; auth_url: string }>('/api/parkour-library/oauth/start'),
  syncParkourLibrary: () =>
    req<{ ok: boolean; synced: number; removed: number; videos: any[] }>('/api/parkour-library/sync', {
      method: 'POST',
    }),
  createParkourUploadSession: (payload: { name: string; size: number; mime_type: string }) =>
    req<{ duplicate: boolean; upload_url?: string; existing?: any; folder_name?: string }>(
      '/api/parkour-library/upload-session',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      }
    ),
  getParkourUploadStatus: (upload_url: string, size: number) =>
    req<{ status: number; offset: number; file_id?: string }>('/api/parkour-library/upload-status', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ upload_url, size }),
    }),
  completeParkourUpload: (file_id: string) =>
    req<{ ok: boolean; video: any }>('/api/parkour-library/upload-complete', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ file_id }),
    }),
  updateParkourVideo: (id: string, payload: { title?: string; is_active?: boolean }) =>
    req<{ ok: boolean; video: any }>(`/api/parkour-library/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  deleteParkourVideo: (id: string) =>
    req<{ ok: boolean; deleted_id: string; drive_deleted?: boolean }>(
      `/api/parkour-library/${encodeURIComponent(id)}`,
      { method: 'DELETE' }
    ),
  parkourPreviewUrl: (id: string) => {
    const token = getAdminToken();
    const qs = token ? `?token=${encodeURIComponent(token)}` : '';
    return `${BASE}/api/parkour-library/${encodeURIComponent(id)}/preview${qs}`;
  },

  // Protected Video Review & Approval Workflow
  getHealth: () =>
    req<{
      ok: boolean;
      runtime?: string;
      mandatory_review?: boolean;
      supabase_configured?: boolean;
      github_dispatch_configured?: boolean;
      admin_auth_configured?: boolean;
      timezone?: string;
    }>('/api/health'),
  getReviewQueue: () =>
    req<{
      ok: boolean;
      mandatory_review: boolean;
      schedule: any;
      counts: {
        generating: number;
        pending_review: number;
        approved_uploading: number;
        published: number;
        rejected: number;
      };
      sections: {
        generating: any[];
        pending_review: any[];
        approved_uploading: any[];
        published: any[];
        rejected: any[];
      };
      runs: any[];
    }>('/api/review-queue'),
  getReviewDetail: (id: string) => req<{ ok: boolean; job: any; runs: any[] }>(`/api/review/${encodeURIComponent(id)}`),
  approveReviewJob: (
    id: string,
    payload: { title: string; description: string; tags: string[]; privacy_status: string }
  ) =>
    req<any>(`/api/review/${encodeURIComponent(id)}/approve`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  rejectReviewJob: (id: string, reason = '') =>
    req<any>(`/api/review/${encodeURIComponent(id)}/reject`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ reason }),
    }),
  deleteReviewJob: (id: string) =>
    req<{ ok: boolean; deleted_job_id: string; deleted_storage_keys?: string[] }>(
      `/api/review/${encodeURIComponent(id)}`,
      { method: 'DELETE' }
    ),
  generateVideoNow: (category = '', requestId = '') =>
    req<{ ok: boolean; duplicate?: boolean; job: any; dispatched: boolean; dispatch_error?: string }>(
      '/api/review/generate-now',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          ...(category ? { category } : {}),
          ...(requestId ? { request_id: requestId } : {}),
        }),
      }
    ),
  reviewVideoUrl: (id: string) => {
    const token = getAdminToken();
    const qs = token ? `?token=${encodeURIComponent(token)}` : '';
    return `${BASE}/api/review/${encodeURIComponent(id)}/video${qs}`;
  },

  // Protected Dashboard Gemini API Key Management
  getGeminiKeyStatus: () =>
    req<{
      ok: boolean;
      table_ready: boolean;
      override_active: boolean;
      source: string;
      key_hint: string;
      updated_at: string | null;
    }>('/api/ai/gemini-key/status'),
  saveGeminiKey: (api_key: string, test_first = true) =>
    req<{
      ok: boolean;
      source: string;
      key_hint: string;
      models_visible: number;
      updated_at: string;
    }>('/api/ai/gemini-key', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ api_key, test_first }),
    }),
  resetGeminiKey: () =>
    req<{ ok: boolean; source: string; key_hint: string }>('/api/ai/gemini-key', {
      method: 'DELETE',
    }),

  // Expert HR & Persistent Skill Memories (Mira)
  getHrOverview: () => req<{ agents: any[] }>('/api/hr/overview'),
  runHrInspection: () => req<any>('/api/hr/inspect', { method: 'POST' }),
};
