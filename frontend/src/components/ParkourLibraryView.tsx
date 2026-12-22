import React, { useEffect, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Film,
  HardDrive,
  Loader2,
  Lock,
  Pencil,
  Play,
  Power,
  RefreshCw,
  RotateCw,
  Trash2,
  Upload,
} from 'lucide-react';
import { api, getAdminToken, setAdminToken } from '../api';

const CHUNK_BYTES = 8 * 1024 * 1024; // 8 MB resumable chunks (Google Drive multiple of 256 KB)
const SUPPORTED_EXT = ['.mp4', '.mov', '.mkv', '.webm', '.avi'];

function fmtBytes(bytes?: number) {
  if (!bytes || bytes <= 0) return '—';
  if (bytes >= 1024 * 1024 * 1024) return `${(bytes / 1024 / 1024 / 1024).toFixed(2)} GB`;
  if (bytes >= 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
  return `${(bytes / 1024).toFixed(1)} KB`;
}

function fmtDur(sec?: number) {
  if (!sec || sec <= 0) return '—';
  const s = Math.round(sec);
  const m = Math.floor(s / 60);
  const h = Math.floor(m / 60);
  if (h > 0) return `${h}:${String(m % 60).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
  return `${m}:${String(s % 60).padStart(2, '0')}`;
}

function extOf(name: string) {
  const i = name.lastIndexOf('.');
  return i >= 0 ? name.slice(i).toLowerCase() : '';
}

export const ParkourLibraryView: React.FC = () => {
  const [tokenInput, setTokenInput] = useState(getAdminToken());
  const [unlocked, setUnlocked] = useState(Boolean(getAdminToken()));

  const [tablesReady, setTablesReady] = useState(true);
  const [driveConfigured, setDriveConfigured] = useState(false);
  const [driveClientConfigured, setDriveClientConfigured] = useState(false);
  const [driveMissing, setDriveMissing] = useState<string[]>([]);
  const [connectingDrive, setConnectingDrive] = useState(false);
  const [folderName, setFolderName] = useState('Lapemint_Background_Library');
  const [videos, setVideos] = useState<any[]>([]);
  const [rotation, setRotation] = useState<any>(null);

  const [loading, setLoading] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [busyId, setBusyId] = useState('');
  const [editingId, setEditingId] = useState('');
  const [editingTitle, setEditingTitle] = useState('');
  const [previewId, setPreviewId] = useState('');

  const [uploading, setUploading] = useState(false);
  const [uploadInfo, setUploadInfo] = useState({ name: '', pct: 0, uploaded: 0, total: 0, status: '' });
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const load = async () => {
    if (!getAdminToken()) {
      setUnlocked(false);
      return;
    }
    setLoading(true);
    try {
      const res = await api.getParkourLibrary();
      setTablesReady(res.tables_ready !== false);
      setDriveConfigured(Boolean(res.drive_configured));
      setDriveClientConfigured(Boolean(res.drive_client_configured));
      setDriveMissing(res.drive_missing_secrets || []);
      setFolderName(res.drive_folder_name || 'Lapemint_Background_Library');
      setVideos(res.videos || []);
      setRotation(res.rotation_state || null);
      setUnlocked(true);
      setError('');
    } catch (err: any) {
      if (err?.status === 401) {
        setAdminToken('');
        setUnlocked(false);
        setError('Invalid Admin API token. Please unlock again.');
      } else {
        setError(err.message || 'Failed to load Parkour Background Library.');
      }
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (unlocked) load();
  }, [unlocked]);

  const handleUnlock = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!tokenInput.trim()) return;
    setAdminToken(tokenInput.trim());
    await load();
  };

  const handleSync = async () => {
    setSyncing(true);
    setError('');
    setNotice('');
    try {
      const res = await api.syncParkourLibrary();
      setNotice(`Synced from Google Drive '${folderName}': ${res.synced} video(s), ${res.removed} stale removed.`);
      setVideos(res.videos || []);
    } catch (err: any) {
      setError(err.message || 'Google Drive sync failed.');
    } finally {
      setSyncing(false);
    }
  };

  const uploadSingleFileResumable = async (file: File) => {
    const ext = extOf(file.name);
    if (!SUPPORTED_EXT.includes(ext)) {
      throw new Error(`Unsupported format '${ext}'. Allowed: ${SUPPORTED_EXT.join(', ')}`);
    }
    if (file.size <= 0) {
      throw new Error('Selected video file is empty.');
    }
    const mime = file.type && file.type.startsWith('video/') ? file.type : 'video/mp4';

    setUploadInfo({ name: file.name, pct: 0, uploaded: 0, total: file.size, status: 'Authorizing Drive upload session...' });
    const session = await api.createParkourUploadSession({ name: file.name, size: file.size, mime_type: mime });
    if (session.duplicate) {
      setNotice(`"${file.name}" already exists in Google Drive '${folderName}' — duplicate skipped.`);
      return;
    }
    const uploadUrl = session.upload_url;
    if (!uploadUrl) throw new Error('Google Drive did not return a resumable upload session URL.');

    let offset = 0;
    let fileId = '';
    let retries = 0;

    while (offset < file.size) {
      const end = Math.min(offset + CHUNK_BYTES, file.size);
      const chunk = file.slice(offset, end);
      setUploadInfo({
        name: file.name,
        pct: Math.round((offset / file.size) * 100),
        uploaded: offset,
        total: file.size,
        status: `Uploading directly to Google Drive (${fmtBytes(offset)} / ${fmtBytes(file.size)})...`,
      });
      try {
        const res = await fetch(uploadUrl, {
          method: 'PUT',
          headers: {
            'Content-Type': mime,
            'Content-Range': `bytes ${offset}-${end - 1}/${file.size}`,
          },
          body: chunk,
        });
        if (res.status === 200 || res.status === 201) {
          const done = await res.json().catch(() => ({}));
          fileId = done.id || '';
          offset = file.size;
          break;
        }
        if (res.status === 308) {
          const rng = res.headers.get('Range') || '';
          const m = rng.match(/bytes=0-(\d+)/i);
          offset = m ? Number(m[1]) + 1 : end;
          retries = 0;
          continue;
        }
        if (res.status === 404 || res.status === 410) {
          throw new Error('Google Drive upload session expired. Please retry uploading this file.');
        }
        throw new Error(`Google Drive chunk upload HTTP ${res.status}`);
      } catch (err) {
        retries += 1;
        if (retries > 4) throw err;
        setUploadInfo((prev) => ({ ...prev, status: `Connection interrupted — resuming (attempt ${retries}/4)...` }));
        await new Promise((r) => setTimeout(r, 1500 * retries));
        const st = await api.getParkourUploadStatus(uploadUrl, file.size);
        if (st.status === 200 || st.status === 201) {
          fileId = st.file_id || '';
          offset = file.size;
          break;
        }
        offset = st.offset || offset;
      }
    }

    if (!fileId) {
      const st = await api.getParkourUploadStatus(uploadUrl, file.size);
      fileId = st.file_id || '';
    }
    if (!fileId) throw new Error('Upload finished, but Google Drive did not return a file ID.');

    setUploadInfo({ name: file.name, pct: 100, uploaded: file.size, total: file.size, status: 'Saving metadata in Supabase...' });
    await api.completeParkourUpload(fileId);
  };

  const handleUploadFiles = async (fileList: FileList | null) => {
    if (!fileList || fileList.length === 0) return;
    setUploading(true);
    setError('');
    setNotice('');
    let okCount = 0;
    let failCount = 0;
    for (const file of Array.from(fileList)) {
      try {
        await uploadSingleFileResumable(file);
        okCount += 1;
      } catch (err: any) {
        failCount += 1;
        setError(`${file.name}: ${err.message || 'Upload failed.'}`);
      }
    }
    setUploading(false);
    setUploadInfo({ name: '', pct: 0, uploaded: 0, total: 0, status: '' });
    if (okCount > 0) {
      setNotice(`Finished: ${okCount} video(s) uploaded to Google Drive '${folderName}'${failCount ? `, ${failCount} failed` : ''}.`);
      await load();
    }
  };

  const handleRename = async (videoId: string) => {
    if (!editingTitle.trim()) return;
    setBusyId(videoId);
    setError('');
    try {
      await api.updateParkourVideo(videoId, { title: editingTitle.trim() });
      setEditingId('');
      setEditingTitle('');
      setNotice('Video renamed in Google Drive & Supabase.');
      await load();
    } catch (err: any) {
      setError(err.message || 'Rename failed.');
    } finally {
      setBusyId('');
    }
  };

  const handleToggle = async (video: any) => {
    setBusyId(video.id);
    setError('');
    try {
      await api.updateParkourVideo(video.id, { is_active: !video.is_active });
      setNotice(`"${video.title}" ${video.is_active ? 'deactivated (excluded from rotation)' : 'activated (included in rotation)'}.`);
      await load();
    } catch (err: any) {
      setError(err.message || 'Status update failed.');
    } finally {
      setBusyId('');
    }
  };

  const handleDelete = async (video: any) => {
    if (!window.confirm(`Permanently delete "${video.title}" from Google Drive and the rotation library?`)) return;
    setBusyId(video.id);
    setError('');
    try {
      await api.deleteParkourVideo(video.id);
      if (previewId === video.id) setPreviewId('');
      setNotice(`Deleted "${video.title}" from Google Drive & Supabase.`);
      await load();
    } catch (err: any) {
      setError(err.message || 'Delete failed.');
    } finally {
      setBusyId('');
    }
  };

  if (!unlocked) {
    return (
      <form onSubmit={handleUnlock} className="max-w-md mx-auto rounded-2xl border border-slate-700 bg-slate-900/90 p-6 space-y-4">
        <div className="flex items-center gap-2 text-amber-300">
          <Lock className="w-5 h-5" />
          <h2 className="text-lg font-extrabold text-white">PARKOUR BACKGROUND LIBRARY — Unlock</h2>
        </div>
        <p className="text-xs text-slate-400">
          Enter your <code className="text-cyan-300">ADMIN_API_TOKEN</code> to manage Google Drive parkour background videos.
        </p>
        {error && <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-2.5 text-xs text-rose-200">{error}</div>}
        <input
          type="password"
          value={tokenInput}
          onChange={(e) => setTokenInput(e.target.value)}
          placeholder="Paste ADMIN_API_TOKEN..."
          className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2.5 text-sm text-white"
        />
        <button
          type="submit"
          disabled={!tokenInput.trim()}
          className="w-full rounded-xl bg-amber-500 hover:bg-amber-400 disabled:opacity-40 py-2.5 text-xs font-extrabold text-slate-950 cursor-pointer"
        >
          Unlock Parkour Library
        </button>
      </form>
    );
  }

  const activeCount = videos.filter((v) => v.is_active).length;

  return (
    <div className="rounded-2xl bg-[#111827] border border-emerald-500/30 p-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <HardDrive className="w-5 h-5 text-emerald-400" />
            <h2 className="text-base font-extrabold text-white">PARKOUR BACKGROUND LIBRARY</h2>
          </div>
          <p className="text-xs text-slate-400 mt-0.5">
            Google Drive Folder: <code className="text-emerald-300">{folderName}</code> · Active:{' '}
            <span className="text-white font-semibold">{activeCount}/{videos.length}</span> videos · Direct resumable browser uploads (600 MB–1.2 GB+)
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            onClick={handleSync}
            disabled={syncing || !driveConfigured || !tablesReady}
            className="px-3 py-1.5 rounded-lg bg-emerald-500/20 hover:bg-emerald-500/30 border border-emerald-500/40 disabled:opacity-40 text-xs font-bold text-emerald-200 flex items-center gap-1.5 cursor-pointer"
          >
            <RotateCw className={`w-3.5 h-3.5 ${syncing ? 'animate-spin' : ''}`} />
            Sync from Drive
          </button>
          <button
            onClick={load}
            disabled={loading}
            className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs text-slate-200 flex items-center gap-1.5 cursor-pointer"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </button>
        </div>
      </div>

      {!tablesReady && (
        <div className="p-3 rounded-xl bg-amber-500/10 border border-amber-500/40 text-xs text-amber-200 flex items-center gap-2">
          <AlertTriangle className="w-4 h-4 shrink-0" />
          <span>
            Supabase table <code>cloud_parkour_videos</code> is not initialized yet. Run{' '}
            <code>supabase/parkour_library.sql</code> in Supabase SQL Editor.
          </span>
        </div>
      )}

      {!driveConfigured && (
        <div className="p-4 rounded-xl bg-amber-500/10 border border-amber-500/40 text-xs text-amber-200 space-y-2.5">
          <div className="font-bold flex items-center gap-1.5">
            <AlertTriangle className="w-4 h-4 shrink-0" />
            {driveClientConfigured
              ? 'One-click Google Drive approval needed for browser uploads & previews'
              : `Missing Worker secrets: ${driveMissing.join(', ') || 'GOOGLE_DRIVE_CLIENT_ID, GOOGLE_DRIVE_CLIENT_SECRET'}`}
          </div>
          {driveClientConfigured ? (
            <div className="flex flex-wrap items-center gap-3">
              <button
                type="button"
                disabled={connectingDrive}
                onClick={async () => {
                  setConnectingDrive(true);
                  setError('');
                  try {
                    const res = await api.startParkourDriveOAuth();
                    window.location.href = res.auth_url;
                  } catch (err: any) {
                    setError(err.message || 'Could not start Google Drive sign-in.');
                    setConnectingDrive(false);
                  }
                }}
                className="px-4 py-2 rounded-xl bg-emerald-500 hover:bg-emerald-400 disabled:opacity-40 text-slate-950 font-extrabold text-xs cursor-pointer"
              >
                {connectingDrive ? 'Opening Google...' : 'Connect Google Drive (1-Click)'}
              </button>
              <span className="text-amber-200/80 text-[11px]">
                Uses your saved Lapemint Google OAuth client (`balmy-coral-517807-j8`) — stores the refresh token securely in Supabase (<code>service_role</code> only).
              </span>
            </div>
          ) : (
            <p className="text-amber-200/85">
              Set <code>GOOGLE_DRIVE_CLIENT_ID</code> and <code>GOOGLE_DRIVE_CLIENT_SECRET</code> on your Cloudflare Worker first.
            </p>
          )}
        </div>
      )}

      {rotation && (
        <div className="rounded-xl bg-slate-950 border border-slate-800 p-3 text-xs flex flex-wrap gap-x-4 gap-y-1.5 items-center">
          <span className="text-slate-400">
            Source Policy: <strong className="text-emerald-300">GOOGLE DRIVE ONLY</strong>
          </span>
          <span className="text-slate-400">
            Drive Videos: <strong className="text-white">{videos.length} total</strong> ({activeCount} active, {videos.length - activeCount} inactive)
          </span>
          <span className="text-slate-400">
            Rotation: <strong className="text-emerald-300">Cycle #{rotation.cycle_number}</strong> · {rotation.remaining_in_cycle} remaining · {rotation.used_count} used
          </span>
          {rotation.last_sync_at && (
            <span className="text-slate-400">
              Last Sync:{' '}
              <strong className={rotation.last_sync_status === 'failed' ? 'text-rose-300' : 'text-emerald-300'}>
                {rotation.last_sync_status || 'ok'}
              </strong>{' '}
              ({new Date(rotation.last_sync_at).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata' })} IST)
            </span>
          )}
          {rotation.last_gameplay_id && (
            <span className="text-slate-400 font-mono text-[11px]">
              Last Drive ID: {rotation.last_gameplay_id}
            </span>
          )}
          {rotation.last_sync_error && (
            <span className="text-rose-300 text-[11px] w-full">Sync Error: {rotation.last_sync_error}</span>
          )}
        </div>
      )}

      {error && <div className="p-2.5 rounded-xl bg-rose-500/10 border border-rose-500/40 text-xs text-rose-200">{error}</div>}
      {notice && (
        <div className="p-2.5 rounded-xl bg-emerald-500/10 border border-emerald-500/40 text-xs text-emerald-200 flex items-center gap-1.5">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{notice}</span>
        </div>
      )}

      {/* Direct Resumable Upload Dropzone */}
      <label
        className={`flex flex-col items-center justify-center p-5 border-2 border-dashed rounded-xl transition ${
          driveConfigured && tablesReady && !uploading
            ? 'border-emerald-500/40 hover:border-emerald-400 cursor-pointer bg-[#0d111a]/60'
            : 'border-slate-700 opacity-50 cursor-not-allowed bg-[#0d111a]/30'
        }`}
      >
        <Upload className="w-6 h-6 text-emerald-400 mb-1" />
        <span className="text-xs font-bold text-white">
          Upload Gameplay Videos (.mp4, .mov, .mkv, .webm, .avi) directly to Google Drive
        </span>
        <span className="text-[11px] text-slate-400 mt-0.5">
          Supports phone & desktop · 8 MB resumable chunks · Auto-resume on drop · Zero Worker payload limit
        </span>
        <input
          type="file"
          multiple
          accept=".mp4,.mov,.mkv,.webm,.avi,video/*"
          disabled={!driveConfigured || !tablesReady || uploading}
          onChange={(e) => {
            handleUploadFiles(e.target.files);
            e.currentTarget.value = '';
          }}
          className="hidden"
        />
      </label>

      {uploading && (
        <div className="space-y-1.5 p-3 rounded-xl bg-slate-950 border border-emerald-500/30">
          <div className="flex justify-between text-xs text-slate-200">
            <span className="truncate pr-2 font-semibold">{uploadInfo.name}</span>
            <span>{uploadInfo.pct}%</span>
          </div>
          <div className="w-full h-2.5 rounded-full bg-slate-800 overflow-hidden">
            <div className="h-full bg-emerald-400 transition-all" style={{ width: `${uploadInfo.pct}%` }} />
          </div>
          <div className="text-[11px] text-slate-400">{uploadInfo.status}</div>
        </div>
      )}

      {/* Video List */}
      {videos.length === 0 ? (
        <div className="rounded-xl bg-[#0d111a] border border-slate-800 p-8 text-center text-xs text-slate-400">
          No parkour background videos registered yet. Upload videos or click <strong>Sync from Drive</strong> after adding Drive secrets.
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          {videos.map((v) => (
            <div
              key={v.id}
              className={`rounded-xl border p-3 space-y-2.5 ${
                v.is_active ? 'bg-[#0d111a] border-slate-800' : 'bg-[#0d111a]/60 border-slate-800/60 opacity-75'
              }`}
            >
              <div className="flex items-start gap-3">
                <div className="w-20 h-28 rounded-lg bg-slate-900 border border-slate-800 overflow-hidden shrink-0 flex items-center justify-center">
                  {v.thumbnail_url ? (
                    <img src={v.thumbnail_url} alt={v.title} className="w-full h-full object-cover" />
                  ) : (
                    <Film className="w-6 h-6 text-slate-600" />
                  )}
                </div>
                <div className="min-w-0 flex-1 space-y-1">
                  {editingId === v.id ? (
                    <div className="flex gap-1">
                      <input
                        value={editingTitle}
                        onChange={(e) => setEditingTitle(e.target.value)}
                        className="flex-1 min-w-0 px-2 py-1 rounded bg-slate-900 border border-slate-600 text-xs text-white"
                      />
                      <button
                        onClick={() => handleRename(v.id)}
                        disabled={busyId === v.id}
                        className="px-2 py-1 rounded bg-emerald-500 text-slate-950 text-[11px] font-bold cursor-pointer"
                      >
                        Save
                      </button>
                    </div>
                  ) : (
                    <div className="text-sm font-bold text-white truncate" title={v.title}>
                      {v.title}
                    </div>
                  )}
                  <div className="flex flex-wrap gap-1.5 text-[10px]">
                    <span
                      className={`px-2 py-0.5 rounded-full font-bold ${
                        v.is_active ? 'bg-emerald-500/20 text-emerald-300' : 'bg-slate-700 text-slate-300'
                      }`}
                    >
                      {v.is_active ? 'ACTIVE' : 'INACTIVE'}
                    </span>
                    <span className="px-2 py-0.5 rounded-full bg-slate-800 text-slate-300 uppercase">
                      {v.upload_status || 'ready'}
                    </span>
                    <span
                      className={`px-2 py-0.5 rounded-full font-bold ${
                        v.is_active ? 'bg-cyan-500/15 text-cyan-300' : 'bg-rose-500/15 text-rose-300'
                      }`}
                    >
                      {v.is_active ? 'Cloud Eligible' : 'Excluded'}
                    </span>
                  </div>
                  <div className="text-[11px] text-slate-400">
                    {fmtBytes(v.file_size_bytes)} · {fmtDur(v.duration_sec)}
                    {v.width && v.height ? ` · ${v.width}×${v.height}` : ''}
                  </div>
                  <div className="text-[10px] text-slate-500 truncate font-mono">
                    Drive ID: {v.drive_file_id}
                  </div>
                  <div className="text-[10px] text-slate-500">
                    Uploaded: {v.created_at ? new Date(v.created_at).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata' }) + ' IST' : '—'}
                  </div>
                </div>
              </div>

              {previewId === v.id && driveConfigured && (
                <video
                  src={api.parkourPreviewUrl(v.id)}
                  controls
                  playsInline
                  preload="metadata"
                  className="w-full max-h-64 rounded-lg bg-black border border-slate-700"
                />
              )}

              <div className="flex flex-wrap gap-1.5 pt-1 border-t border-slate-800/80">
                <button
                  onClick={() => setPreviewId((cur) => (cur === v.id ? '' : v.id))}
                  disabled={!driveConfigured}
                  className="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-[11px] text-slate-200 flex items-center gap-1 cursor-pointer"
                >
                  <Play className="w-3 h-3" /> {previewId === v.id ? 'Hide' : 'Preview'}
                </button>
                <button
                  onClick={() => {
                    setEditingId(v.id);
                    setEditingTitle(v.title);
                  }}
                  disabled={busyId === v.id}
                  className="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-[11px] text-slate-200 flex items-center gap-1 cursor-pointer"
                >
                  <Pencil className="w-3 h-3" /> Rename
                </button>
                <button
                  onClick={() => handleToggle(v)}
                  disabled={busyId === v.id}
                  className="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-[11px] text-slate-200 flex items-center gap-1 cursor-pointer"
                >
                  {busyId === v.id ? <Loader2 className="w-3 h-3 animate-spin" /> : <Power className="w-3 h-3" />}
                  {v.is_active ? 'Deactivate' : 'Activate'}
                </button>
                <button
                  onClick={() => handleDelete(v)}
                  disabled={busyId === v.id}
                  className="px-2.5 py-1 rounded-lg bg-rose-500/20 hover:bg-rose-500/30 disabled:opacity-40 text-[11px] text-rose-300 flex items-center gap-1 ml-auto cursor-pointer"
                >
                  <Trash2 className="w-3 h-3" /> Delete
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
};
