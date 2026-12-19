import React, { useEffect, useState } from 'react';
import { Gamepad2, Pencil, Trash2, Upload } from 'lucide-react';
import { api } from '../api';
import { GameplayAsset } from '../types';

const DIRECT_UPLOAD_LIMIT = 32 * 1024 * 1024;
const CHUNK_SIZE = 16 * 1024 * 1024;

function postFormDataWithProgress(url: string, fd: FormData, onProgress: (loaded: number, total: number) => void): Promise<any> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', url);
    xhr.timeout = 600000;
    xhr.upload.onprogress = (ev) => {
      if (ev.lengthComputable) onProgress(ev.loaded, ev.total);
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

async function uploadVideoToStudio(file: File, onProgress: (pct: number) => void): Promise<any> {
  const title = file.name.replace(/\.[^.]+$/, '');
  if (file.size <= DIRECT_UPLOAD_LIMIT) {
    const fd = new FormData();
    fd.append('file', file);
    fd.append('title', title);
    return postFormDataWithProgress('/api/gameplay/upload', fd, (loaded, total) => {
      onProgress(Math.min(99, Math.round((loaded / Math.max(1, total)) * 100)));
    });
  }

  const totalChunks = Math.ceil(file.size / CHUNK_SIZE);
  const uploadId = Array.from(crypto.getRandomValues(new Uint8Array(8)), (b) => b.toString(16).padStart(2, '0')).join('');
  for (let idx = 0; idx < totalChunks; idx += 1) {
    const start = idx * CHUNK_SIZE;
    const end = Math.min(file.size, start + CHUNK_SIZE);
    const fd = new FormData();
    fd.append('upload_id', uploadId);
    fd.append('chunk_index', String(idx));
    fd.append('file', file.slice(start, end), `${file.name}.part${idx}`);
    await postFormDataWithProgress('/api/gameplay/upload-chunk', fd, (loaded) => {
      onProgress(Math.min(98, Math.round(((start + loaded) / file.size) * 100)));
    });
  }

  const res = await fetch('/api/gameplay/upload-finish', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      upload_id: uploadId,
      filename: file.name,
      total_chunks: totalChunks,
      title,
    }),
  });
  if (!res.ok) {
    throw new Error((await res.text()) || `Upload finish failed (HTTP ${res.status})`);
  }
  return res.json();
}

export const GameplayView: React.FC = () => {
  const [items, setItems] = useState<GameplayAsset[]>([]);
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
        await uploadVideoToStudio(file, (pct) => setUploadProgress(pct));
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

  return (
    <div className="p-5 max-w-6xl mx-auto space-y-5">
      <div>
        <h2 className="text-xl font-extrabold text-white flex items-center gap-2">
          <Gamepad2 className="w-5 h-5 text-amber-400" />
          Parkour Background Gameplay Library
        </h2>
        <p className="text-xs text-slate-400">
          Upload your Minecraft / GTA / Subway Surfers parkour clips directly from your PC. Videos are saved permanently and composited locally for fast Shorts rendering.
        </p>
      </div>

      {msg && <div className="px-4 py-2 rounded-xl bg-slate-800 text-xs text-amber-200">{msg}</div>}

      <label className={`rounded-2xl bg-[#151b2b] border-2 border-dashed border-slate-700 hover:border-amber-500/60 p-8 flex flex-col items-center justify-center transition-colors ${busy ? 'opacity-50 cursor-not-allowed' : 'cursor-pointer'}`}>
        <Upload className="w-7 h-7 text-amber-400 mb-2" />
        <span className="text-sm font-bold text-white">Upload Parkour Video(s) from PC</span>
        <span className="text-xs text-slate-400 mt-1">MP4, MOV, MKV, WebM — saved permanently in your library (large videos auto-chunked)</span>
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
                  {gp.fps} fps · {gp.file_size_bytes ? `${(gp.file_size_bytes / (1024 * 1024)).toFixed(1)} MB` : 'Saved'}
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
