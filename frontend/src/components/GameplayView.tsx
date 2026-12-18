import React, { useEffect, useState } from 'react';
import { FolderOpen, Gamepad2, Pencil, Trash2, Upload } from 'lucide-react';
import { api } from '../api';
import { GameplayAsset } from '../types';

const UPLOAD_CHUNK_BYTES = 16 * 1024 * 1024;
const MAX_UPLOAD_RETRIES = 3;

function sleep(ms: number) {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

function driveUploadRequest(
  url: string,
  file: File,
  start: number,
  end: number,
  onProgress: (sent: number) => void
): Promise<{ status: number; body: string }> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('PUT', url);
    xhr.timeout = 120000;
    xhr.setRequestHeader('Content-Type', file.type || 'application/octet-stream');
    xhr.setRequestHeader('Content-Range', `bytes ${start}-${end}/${file.size}`);
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress(event.loaded);
    };
    xhr.onload = () => resolve({ status: xhr.status, body: xhr.responseText });
    xhr.onerror = () => reject(new Error('Network interrupted while sending a Google Drive upload chunk.'));
    xhr.ontimeout = () => reject(new Error('Google Drive upload chunk timed out.'));
    xhr.send(file.slice(start, end + 1));
  });
}

export const GameplayView: React.FC = () => {
  const [items, setItems] = useState<GameplayAsset[]>([]);
  const [folderPath, setFolderPath] = useState('');
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');
  const [uploadProgress, setUploadProgress] = useState<number | null>(null);
  const [driveStatus, setDriveStatus] = useState<{ connected: boolean; error?: string }>({ connected: false });

  const load = async () => {
    const res = await api.getGameplay();
    setItems(res.items || []);
    setDriveStatus(res.drive_status || { connected: false });
  };

  useEffect(() => {
    load().catch(() => {});
  }, []);

  const hasExplicitSelection = items.some((item) => item.is_active !== 1);

  const handleUpload = async (file: File | undefined) => {
    if (!file) return;
    setBusy(true);
    setUploadProgress(0);
    setMsg(`Uploading parkour video ${file.name}...`);
    try {
      const savedSession = sessionStorage.getItem('lapemintDriveUpload');
      let uploadUrl = '';
      let offset = 0;
      let uploadedFileId = '';
      if (savedSession) {
        try {
          const parsed = JSON.parse(savedSession);
          if (parsed.name === file.name && parsed.size === file.size && parsed.lastModified === file.lastModified) {
            const state = await api.getGameplayUploadStatus(parsed.uploadUrl, file.size);
            uploadUrl = parsed.uploadUrl;
            offset = state.offset;
            uploadedFileId = state.file_id || '';
          }
        } catch {
          sessionStorage.removeItem('lapemintDriveUpload');
        }
      }

      if (!uploadUrl) {
        const session = await api.createGameplayUploadSession({
          name: file.name,
          size: file.size,
          mime_type: file.type || 'application/octet-stream',
        });
        if (session.duplicate) {
          setMsg(`Already in your Drive library: ${session.existing?.title || file.name}. No duplicate was uploaded.`);
          await load();
          return;
        }
        uploadUrl = session.upload_url!;
        sessionStorage.setItem('lapemintDriveUpload', JSON.stringify({
          name: file.name,
          size: file.size,
          lastModified: file.lastModified,
          uploadUrl,
        }));
      }

      while (offset < file.size) {
        const end = Math.min(offset + UPLOAD_CHUNK_BYTES, file.size) - 1;
        let sent = false;
        for (let attempt = 0; attempt < MAX_UPLOAD_RETRIES && !sent; attempt += 1) {
          try {
            const response = await driveUploadRequest(uploadUrl, file, offset, end, (loaded) => {
              setUploadProgress(Math.min(99, Math.floor(((offset + loaded) / file.size) * 100)));
            });
            if (response.status === 200 || response.status === 201) {
              uploadedFileId = JSON.parse(response.body).id;
              offset = file.size;
              sent = true;
            } else if (response.status === 308) {
              const state = await api.getGameplayUploadStatus(uploadUrl, file.size);
              if (state.status === 200 || state.status === 201) {
                uploadedFileId = state.file_id || '';
                offset = file.size;
                sent = true;
              } else if (state.offset > offset) {
                offset = state.offset;
                sent = true;
              } else {
                throw new Error('Google Drive has not acknowledged this upload chunk yet.');
              }
            } else {
              throw new Error(`Google Drive rejected an upload chunk (HTTP ${response.status}).`);
            }
          } catch (error) {
            if (attempt === MAX_UPLOAD_RETRIES - 1) throw error;
            await sleep(700 * (attempt + 1));
            const state = await api.getGameplayUploadStatus(uploadUrl, file.size);
            if (state.status === 200 || state.status === 201) {
              uploadedFileId = state.file_id || '';
              offset = file.size;
              sent = true;
            } else if (state.status === 308) {
              if (state.offset > offset) {
                offset = state.offset;
                sent = true;
              }
            }
          }
        }
        setUploadProgress(Math.min(99, Math.floor((offset / file.size) * 100)));
      }
      if (!uploadedFileId) {
        const state = await api.getGameplayUploadStatus(uploadUrl, file.size);
        if (state.status !== 200 && state.status !== 201) {
          throw new Error('Google Drive did not confirm the completed upload.');
        }
        uploadedFileId = state.file_id || '';
        if (!uploadedFileId) throw new Error('Google Drive returned no file ID for the completed upload.');
      }
      await api.completeGameplayUpload(uploadedFileId);
      sessionStorage.removeItem('lapemintDriveUpload');
      setUploadProgress(100);
      setMsg('Video saved to your Google Drive background library.');
      await load();
    } catch (err: any) {
      setMsg(`Error: ${err.message}`);
    } finally {
      setBusy(false);
      window.setTimeout(() => setUploadProgress(null), 1200);
    }
  };

  const handleLinkFolder = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!folderPath.trim()) return;
    setBusy(true);
    try {
      const res = await api.linkGameplayFolder(folderPath.trim());
      setMsg(`Added ${res.added} gameplay video(s).`);
      setFolderPath('');
      await load();
    } catch (err: any) {
      setMsg(`Error: ${err.message}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="p-5 max-w-6xl mx-auto space-y-5">
      <div>
        <h2 className="text-xl font-extrabold text-white flex items-center gap-2">
          <Gamepad2 className="w-5 h-5 text-amber-400" />
          Parkour Background Gameplay Library
        </h2>
        <p className="text-xs text-slate-400">
          Upload or link your Minecraft / GTA / Subway Surfers parkour clips. Every Short picks a fresh segment from this pool and composites your timed image overlays + Hindi captions over it.
        </p>
      </div>

      {msg && <div className="px-4 py-2 rounded-xl bg-slate-800 text-xs text-amber-200">{msg}</div>}

      <div className={`px-4 py-3 rounded-xl border text-xs ${driveStatus.connected ? 'bg-emerald-500/10 border-emerald-500/30 text-emerald-200' : 'bg-amber-500/10 border-amber-500/30 text-amber-200'}`}>
        {driveStatus.connected
          ? 'Google Drive connected. New background videos are uploaded directly to your permanent Drive library.'
          : `Google Drive is not ready. Reconnect Google in Connectors and approve Drive access.${driveStatus.error ? ` ${driveStatus.error}` : ''}`}
      </div>

      <div className="grid md:grid-cols-2 gap-4">
        <form onSubmit={handleLinkFolder} className="rounded-2xl bg-[#151b2b] border border-slate-800 p-4 space-y-3">
          <div className="text-sm font-bold text-white flex items-center gap-2">
            <FolderOpen className="w-4 h-4 text-amber-400" />
            Link Google Drive or Local Parkour Folder
          </div>
          <div className="flex gap-2">
            <input
              value={folderPath}
              onChange={(e) => setFolderPath(e.target.value)}
              placeholder="https://drive.google.com/drive/folders/... or local path"
              className="flex-1 px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white focus:outline-none focus:border-amber-400"
            />
            <button disabled={busy} className="px-4 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-xs font-bold text-white cursor-pointer">
              Link Folder
            </button>
          </div>
        </form>

        <label className={`rounded-2xl bg-[#151b2b] border border-dashed border-slate-700 hover:border-amber-500/60 p-4 flex flex-col items-center justify-center ${busy || !driveStatus.connected ? 'opacity-50 cursor-not-allowed' : 'cursor-pointer'}`}>
          <Upload className="w-6 h-6 text-amber-400 mb-1.5" />
          <span className="text-sm font-bold text-white">Upload Permanently to Google Drive</span>
          <input
            type="file"
            accept=".mp4,.mov,.mkv,.webm,.avi,video/*"
            className="hidden"
            disabled={busy || !driveStatus.connected}
            onChange={(e) => handleUpload(e.target.files?.[0])}
          />
        </label>
      </div>

      {uploadProgress !== null && (
        <div className="space-y-1">
          <div className="flex justify-between text-[11px] text-slate-300"><span>Google Drive upload</span><span>{uploadProgress}%</span></div>
          <div className="h-2 rounded-full bg-slate-800 overflow-hidden"><div className="h-full bg-amber-400 transition-all" style={{ width: `${uploadProgress}%` }} /></div>
        </div>
      )}

      <div className="flex items-center justify-between gap-2">
        <div className="text-xs font-bold text-slate-200">Saved gameplay videos ({items.length})</div>
        {hasExplicitSelection && (
          <button
            disabled={busy}
            onClick={async () => { await api.selectGameplay(null); await load(); }}
            className="px-2.5 py-1 rounded-lg bg-slate-800 text-[10px] text-slate-200 cursor-pointer"
          >
            Use Random Library
          </button>
        )}
      </div>

      <div className="grid sm:grid-cols-2 md:grid-cols-3 gap-4">
        {items.map((gp) => (
          <div key={gp.id} className="rounded-2xl bg-[#151b2b] border border-slate-800 overflow-hidden flex flex-col">
            <div className="aspect-video bg-black relative">
              {gp.source_type === 'google_drive'
                ? <video src={`/api/media/gameplay/${gp.id}/video`} controls preload="metadata" className="w-full h-full object-contain" />
                : <img src={`/api/media/gameplay/${gp.id}/thumb`} alt={gp.title} className="w-full h-full object-cover" />}
              <span className="absolute bottom-2 right-2 px-2 py-0.5 rounded bg-black/80 text-[10px] font-bold text-white">
                {gp.duration_sec.toFixed(1)}s · {gp.width}x{gp.height}
              </span>
            </div>
            <div className="p-3 flex items-center justify-between gap-2">
              <div className="min-w-0">
                <div className="text-xs font-bold text-white truncate">{gp.title}</div>
                <div className="text-[10px] text-slate-400">
                  {gp.fps} fps · {gp.source_type === 'google_drive' ? `${((gp.file_size_bytes || 0) / (1024 * 1024)).toFixed(0)} MB · Drive` : gp.source_type}
                </div>
                {gp.created_at && <div className="text-[10px] text-slate-500">{new Date(gp.created_at).toLocaleDateString()}</div>}
              </div>
            </div>
            <div className="px-3 pb-3 flex flex-wrap gap-2">
              <button
                disabled={busy}
                onClick={async () => { await api.selectGameplay(hasExplicitSelection && gp.is_active === 1 ? null : gp.id); await load(); }}
                className={`px-2.5 py-1 rounded-lg text-[10px] font-bold cursor-pointer ${hasExplicitSelection && gp.is_active === 1 ? 'bg-emerald-500/20 text-emerald-300' : 'bg-slate-800 text-slate-200'}`}
              >
                {hasExplicitSelection && gp.is_active === 1 ? 'Selected for Shorts' : 'Select for Shorts'}
              </button>
              <button
                disabled={busy}
                onClick={async () => {
                  const title = window.prompt('Rename gameplay video', gp.title);
                  if (title?.trim()) { await api.renameGameplay(gp.id, title.trim()); await load(); }
                }}
                className="p-1.5 rounded-lg bg-slate-800 text-slate-300 cursor-pointer"
                title="Rename"
              >
                <Pencil className="w-3.5 h-3.5" />
              </button>
              <button
                disabled={busy}
                onClick={async () => {
                  if (!window.confirm(gp.source_type === 'google_drive' ? 'Permanently delete this video from Google Drive?' : 'Remove this video from the library?')) return;
                  await api.deleteGameplay(gp.id);
                  await load();
                }}
                className="p-1.5 rounded-lg bg-rose-500/15 hover:bg-rose-500/30 text-rose-300 cursor-pointer"
                title="Delete"
              >
                <Trash2 className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
};
