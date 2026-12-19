import React, { useEffect, useState } from 'react';
import { FolderOpen, Gamepad2, Pencil, Trash2, Upload } from 'lucide-react';
import { api } from '../api';
import { GameplayAsset } from '../types';

function uploadVideoWithProgress(file: File, onProgress: (pct: number) => void): Promise<any> {
  return new Promise((resolve, reject) => {
    const fd = new FormData();
    fd.append('file', file);
    fd.append('title', file.name.replace(/\.[^.]+$/, ''));

    const xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/gameplay/upload');
    xhr.timeout = 600000;
    xhr.upload.onprogress = (ev) => {
      if (ev.lengthComputable) {
        onProgress(Math.min(99, Math.round((ev.loaded / ev.total) * 100)));
      }
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText));
        } catch {
          resolve({ ok: true });
        }
      } else {
        reject(new Error(xhr.responseText || `Upload failed (HTTP ${xhr.status})`));
      }
    };
    xhr.onerror = () => reject(new Error('Network error while uploading parkour video.'));
    xhr.ontimeout = () => reject(new Error('Upload timed out.'));
    xhr.send(fd);
  });
}

export const GameplayView: React.FC = () => {
  const [items, setItems] = useState<GameplayAsset[]>([]);
  const [folderPath, setFolderPath] = useState('');
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');
  const [uploadProgress, setUploadProgress] = useState<number | null>(null);

  const load = async () => {
    const res = await api.getGameplay();
    setItems(res.items || []);
  };

  useEffect(() => {
    load().catch(() => {});
  }, []);

  const hasExplicitSelection = items.some((item) => item.is_active !== 1);

  const handleUpload = async (fileList: FileList | null) => {
    if (!fileList || fileList.length === 0) return;
    const files = Array.from(fileList);
    setBusy(true);
    setUploadProgress(0);
    try {
      for (let i = 0; i < files.length; i += 1) {
        const file = files[i];
        setMsg(`Uploading parkour video (${i + 1}/${files.length}): ${file.name}...`);
        await uploadVideoWithProgress(file, (pct) => setUploadProgress(pct));
      }
      setUploadProgress(100);
      setMsg(`Saved ${files.length} parkour video(s) permanently to your library.`);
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
          Upload your Minecraft / GTA / Subway Surfers parkour clips directly. Videos are saved permanently and composited locally for fast, reliable Shorts rendering.
        </p>
      </div>

      {msg && <div className="px-4 py-2 rounded-xl bg-slate-800 text-xs text-amber-200">{msg}</div>}

      <div className="px-4 py-3 rounded-xl border text-xs bg-emerald-500/10 border-emerald-500/30 text-emerald-200">
        Direct permanent upload enabled. Uploaded parkour clips are backed up automatically and stay saved across reloads and restarts.
      </div>

      <div className="grid md:grid-cols-2 gap-4">
        <label className={`rounded-2xl bg-[#151b2b] border border-dashed border-slate-700 hover:border-amber-500/60 p-4 flex flex-col items-center justify-center ${busy ? 'opacity-50 cursor-not-allowed' : 'cursor-pointer'}`}>
          <Upload className="w-6 h-6 text-amber-400 mb-1.5" />
          <span className="text-sm font-bold text-white">Upload Parkour Video(s) Permanently</span>
          <span className="text-[11px] text-slate-400 mt-0.5">MP4, MOV, MKV, WebM</span>
          <input
            type="file"
            multiple
            accept=".mp4,.mov,.mkv,.webm,.avi,video/*"
            className="hidden"
            disabled={busy}
            onChange={(e) => {
              handleUpload(e.target.files);
              e.target.value = '';
            }}
          />
        </label>

        <form onSubmit={handleLinkFolder} className="rounded-2xl bg-[#151b2b] border border-slate-800 p-4 space-y-3">
          <div className="text-sm font-bold text-white flex items-center gap-2">
            <FolderOpen className="w-4 h-4 text-amber-400" />
            Scan Server/Local Parkour Folder
          </div>
          <div className="flex gap-2">
            <input
              value={folderPath}
              onChange={(e) => setFolderPath(e.target.value)}
              placeholder="/path/to/parkour-clips"
              className="flex-1 px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white focus:outline-none focus:border-amber-400"
            />
            <button disabled={busy} className="px-4 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-xs font-bold text-white cursor-pointer">
              Scan
            </button>
          </div>
        </form>
      </div>

      {uploadProgress !== null && (
        <div className="space-y-1">
          <div className="flex justify-between text-[11px] text-slate-300"><span>Uploading & saving permanently</span><span>{uploadProgress}%</span></div>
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
              <video src={`/api/media/gameplay/${gp.id}/video`} controls preload="metadata" className="w-full h-full object-contain" />
              <span className="absolute bottom-2 right-2 px-2 py-0.5 rounded bg-black/80 text-[10px] font-bold text-white">
                {gp.duration_sec.toFixed(1)}s · {gp.width}x{gp.height}
              </span>
            </div>
            <div className="p-3 flex items-center justify-between gap-2">
              <div className="min-w-0">
                <div className="text-xs font-bold text-white truncate">{gp.title}</div>
                <div className="text-[10px] text-slate-400">
                  {gp.fps} fps · {gp.file_size_bytes ? `${(gp.file_size_bytes / (1024 * 1024)).toFixed(1)} MB · ` : ''}{gp.source_type}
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
                  if (!window.confirm('Permanently delete this parkour video from the library?')) return;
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
