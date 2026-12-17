import React, { useEffect, useState } from 'react';
import { FolderOpen, Gamepad2, Trash2, Upload } from 'lucide-react';
import { api } from '../api';
import { GameplayAsset } from '../types';

export const GameplayView: React.FC = () => {
  const [items, setItems] = useState<GameplayAsset[]>([]);
  const [folderPath, setFolderPath] = useState('');
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');

  const load = async () => {
    const res = await api.getGameplay();
    setItems(res.items || []);
  };

  useEffect(() => {
    load().catch(() => {});
  }, []);

  const handleUpload = async (file: File | undefined) => {
    if (!file) return;
    setBusy(true);
    setMsg(`Uploading parkour video ${file.name}...`);
    try {
      const fd = new FormData();
      fd.append('file', file);
      fd.append('title', file.name.replace(/\.[^.]+$/, ''));
      await api.uploadGameplay(fd);
      setMsg('Parkour gameplay added!');
      await load();
    } catch (err: any) {
      setMsg(`Error: ${err.message}`);
    } finally {
      setBusy(false);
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

      <div className="grid md:grid-cols-2 gap-4">
        <form onSubmit={handleLinkFolder} className="rounded-2xl bg-[#151b2b] border border-slate-800 p-4 space-y-3">
          <div className="text-sm font-bold text-white flex items-center gap-2">
            <FolderOpen className="w-4 h-4 text-amber-400" />
            Link Local Parkour Videos Folder
          </div>
          <div className="flex gap-2">
            <input
              value={folderPath}
              onChange={(e) => setFolderPath(e.target.value)}
              placeholder="C:\path\to\parkour-clips"
              className="flex-1 px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white focus:outline-none focus:border-amber-400"
            />
            <button disabled={busy} className="px-4 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-xs font-bold text-white cursor-pointer">
              Link Folder
            </button>
          </div>
        </form>

        <label className="rounded-2xl bg-[#151b2b] border border-dashed border-slate-700 hover:border-amber-500/60 p-4 flex flex-col items-center justify-center cursor-pointer">
          <Upload className="w-6 h-6 text-amber-400 mb-1.5" />
          <span className="text-sm font-bold text-white">Upload Parkour Gameplay Video (.mp4 / .mov)</span>
          <input
            type="file"
            accept="video/*"
            className="hidden"
            onChange={(e) => handleUpload(e.target.files?.[0])}
          />
        </label>
      </div>

      <div className="grid sm:grid-cols-2 md:grid-cols-3 gap-4">
        {items.map((gp) => (
          <div key={gp.id} className="rounded-2xl bg-[#151b2b] border border-slate-800 overflow-hidden flex flex-col">
            <div className="aspect-video bg-black relative">
              <img src={`/api/media/gameplay/${gp.id}/thumb`} alt={gp.title} className="w-full h-full object-cover" />
              <span className="absolute bottom-2 right-2 px-2 py-0.5 rounded bg-black/80 text-[10px] font-bold text-white">
                {gp.duration_sec.toFixed(1)}s · {gp.width}x{gp.height}
              </span>
            </div>
            <div className="p-3 flex items-center justify-between gap-2">
              <div className="min-w-0">
                <div className="text-xs font-bold text-white truncate">{gp.title}</div>
                <div className="text-[10px] text-slate-400">{gp.fps} fps · {gp.source_type}</div>
              </div>
              <button
                onClick={async () => {
                  await api.deleteGameplay(gp.id);
                  await load();
                }}
                className="p-1.5 rounded-lg bg-rose-500/15 hover:bg-rose-500/30 text-rose-300 cursor-pointer"
                title="Remove"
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
