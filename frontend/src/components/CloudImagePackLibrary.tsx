import React, { useEffect, useState } from 'react';
import JSZip from 'jszip';
import {
  CheckCircle2,
  Cloud,
  FolderPlus,
  Image as ImageIcon,
  Pencil,
  Power,
  RefreshCw,
  Trash2,
  Upload,
} from 'lucide-react';
import { api } from '../api';

const ALLOWED_EXT = ['.png', '.jpg', '.jpeg', '.webp'];
const CATEGORIES = ['minecraft', 'mobs', 'structures', 'biomes', 'memes', 'characters', 'effects', 'other'];

function extOf(name: string) {
  const i = name.lastIndexOf('.');
  return i >= 0 ? name.slice(i).toLowerCase() : '';
}

function mimeFromExt(name: string) {
  const e = extOf(name);
  if (e === '.png') return 'image/png';
  if (e === '.webp') return 'image/webp';
  return 'image/jpeg';
}

function fmtBytes(bytes: number) {
  if (!bytes) return '0 KB';
  if (bytes >= 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(2)} MB`;
  return `${(bytes / 1024).toFixed(1)} KB`;
}

export const CloudImagePackLibrary: React.FC = () => {
  const [packs, setPacks] = useState<any[]>([]);
  const [legacyPacks, setLegacyPacks] = useState<any[]>([]);
  const [legacyCount, setLegacyCount] = useState(0);
  const [bucket, setBucket] = useState('studio-state');
  const [tablesReady, setTablesReady] = useState(true);
  const [loading, setLoading] = useState(false);

  const [newName, setNewName] = useState('');
  const [newCategory, setNewCategory] = useState('minecraft');
  const [newDesc, setNewDesc] = useState('');
  const [selectedPackId, setSelectedPackId] = useState('');
  const [editingId, setEditingId] = useState('');
  const [editingName, setEditingName] = useState('');

  const [uploading, setUploading] = useState(false);
  const [progress, setProgress] = useState({ done: 0, total: 0, skipped: 0, failed: 0, filePct: 0, current: '' });
  const [showAllPreviews, setShowAllPreviews] = useState(false);
  const [statusMsg, setStatusMsg] = useState('');
  const [errMsg, setErrMsg] = useState('');
  const [uploadErrors, setUploadErrors] = useState<string[]>([]);
  const MAX_IMAGE_BYTES = 15 * 1024 * 1024;
  const MAX_ZIP_UNCOMPRESSED_BYTES = 250 * 1024 * 1024;

  const load = async () => {
    setLoading(true);
    setErrMsg('');
    try {
      const res = await api.getCloudImagePacks();
      setBucket(res.bucket || 'studio-state');
      setTablesReady(res.tables_ready !== false);
      setPacks(res.packs || []);
      setLegacyPacks(res.legacy_packs || []);
      setLegacyCount(res.legacy_image_count || 0);
      if (!selectedPackId && res.packs?.length) {
        setSelectedPackId(res.packs[0].id);
      }
    } catch (err: any) {
      setErrMsg(err.message || 'Could not load cloud image packs.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, []);

  const handleCreatePack = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newName.trim()) return;
    setErrMsg('');
    try {
      const res = await api.createCloudImagePack({
        name: newName.trim(),
        category: newCategory,
        description: newDesc.trim(),
      });
      setNewName('');
      setNewDesc('');
      setStatusMsg(`Created pack "${res.pack?.name || newName.trim()}".`);
      await load();
      if (res.pack?.id) setSelectedPackId(res.pack.id);
    } catch (err: any) {
      setErrMsg(err.message || 'Failed to create pack.');
    }
  };

  const handleRename = async (packId: string) => {
    if (!editingName.trim()) return;
    setErrMsg('');
    try {
      await api.updateCloudImagePack(packId, { name: editingName.trim() });
      setEditingId('');
      setEditingName('');
      await load();
    } catch (err: any) {
      setErrMsg(err.message || 'Failed to rename pack.');
    }
  };

  const handleToggle = async (pack: any) => {
    setErrMsg('');
    try {
      await api.updateCloudImagePack(pack.id, { enabled: !pack.enabled });
      setStatusMsg(`Pack "${pack.name}" ${pack.enabled ? 'disabled' : 'enabled'}.`);
      await load();
    } catch (err: any) {
      setErrMsg(err.message || 'Failed to update pack.');
    }
  };

  const handleDeletePack = async (pack: any) => {
    if (!window.confirm(`Delete cloud pack "${pack.name}" and its ${pack.image_count} image(s)?`)) return;
    setErrMsg('');
    try {
      await api.deleteCloudImagePack(pack.id);
      setStatusMsg(`Deleted pack "${pack.name}".`);
      if (selectedPackId === pack.id) setSelectedPackId('');
      await load();
    } catch (err: any) {
      setErrMsg(err.message || 'Failed to delete pack.');
    }
  };

  const handleDeleteImage = async (packId: string, img: any) => {
    if (!window.confirm(`Delete "${img.file_name}"?`)) return;
    setErrMsg('');
    try {
      await api.deleteCloudImageAsset(packId, img.id);
      await load();
    } catch (err: any) {
      setErrMsg(err.message || 'Failed to delete image.');
    }
  };

  const extractUploadQueue = async (files: FileList): Promise<{ queue: File[]; warnings: string[] }> => {
    const queue: File[] = [];
    const warnings: string[] = [];
    for (const f of Array.from(files)) {
      const ext = extOf(f.name);
      if (ext === '.zip') {
        if (f.size > MAX_ZIP_UNCOMPRESSED_BYTES) {
          warnings.push(`${f.name}: ZIP archive exceeds 250 MB browser limit (${fmtBytes(f.size)}). Split into smaller ZIPs.`);
          continue;
        }
        const zip = await JSZip.loadAsync(f);
        let zipBytes = 0;
        for (const [entryName, entry] of Object.entries(zip.files)) {
          if (entry.dir) continue;
          if (entryName.startsWith('__MACOSX/') || entryName.includes('/.')) continue;
          const e = extOf(entryName);
          if (!ALLOWED_EXT.includes(e)) continue;
          const blob = await entry.async('blob');
          zipBytes += blob.size;
          if (zipBytes > MAX_ZIP_UNCOMPRESSED_BYTES) {
            warnings.push(`${f.name}: Stopped extracting after 250 MB uncompressed limit to protect browser memory.`);
            break;
          }
          const cleanBase = entryName.split('/').pop() || 'image.png';
          if (blob.size > MAX_IMAGE_BYTES) {
            warnings.push(`${cleanBase}: Exceeds 15 MB per-image limit (${fmtBytes(blob.size)}).`);
            continue;
          }
          if (blob.size === 0) {
            warnings.push(`${cleanBase}: File is empty (0 bytes).`);
            continue;
          }
          queue.push(new File([blob], cleanBase, { type: mimeFromExt(cleanBase) }));
        }
      } else if (ALLOWED_EXT.includes(ext)) {
        if (f.size > MAX_IMAGE_BYTES) {
          warnings.push(`${f.name}: Exceeds 15 MB per-image limit (${fmtBytes(f.size)}).`);
        } else if (f.size === 0) {
          warnings.push(`${f.name}: File is empty (0 bytes).`);
        } else {
          queue.push(f);
        }
      } else {
        warnings.push(`${f.name}: Unsupported type '${ext || 'unknown'}'. Allowed: PNG, JPG, JPEG, WEBP, or .ZIP.`);
      }
    }
    return { queue, warnings };
  };

  const handleUpload = async (fileList: FileList | null) => {
    if (!fileList || fileList.length === 0) return;
    if (!selectedPackId) {
      setErrMsg('Create or select a cloud image pack first.');
      return;
    }
    setUploading(true);
    setErrMsg('');
    setUploadErrors([]);
    setStatusMsg('Preparing files / extracting ZIP...');
    try {
      const { queue, warnings } = await extractUploadQueue(fileList);
      const allErrors = [...warnings];
      if (queue.length === 0) {
        setUploadErrors(allErrors);
        setErrMsg(
          allErrors[0] ||
            'No supported images found. Allowed: PNG, JPG, JPEG, WEBP (max 15 MB each, or .zip containing them).'
        );
        setUploading(false);
        return;
      }
      let done = 0;
      let skipped = 0;
      let failed = warnings.length;
      setProgress({ done: 0, total: queue.length, skipped: 0, failed, filePct: 0, current: '' });
      for (const file of queue) {
        setProgress((p) => ({ ...p, current: file.name, filePct: 0 }));
        try {
          const res = await api.uploadCloudImageFile(selectedPackId, file, (pct) => {
            setProgress((p) => ({ ...p, filePct: pct }));
          });
          if (res.duplicate) skipped += 1;
          else done += 1;
        } catch (err: any) {
          failed += 1;
          const msg =
            err?.status === 401
              ? 'Unauthorized (401): Unlock with your ADMIN_API_TOKEN first.'
              : err.message || 'Upload failed';
          allErrors.push(`${file.name}: ${msg}`);
          setErrMsg(`${file.name}: ${msg}`);
          if (err?.status === 401) break;
        }
        setProgress({ done, total: queue.length, skipped, failed, filePct: 100, current: file.name });
      }
      setUploadErrors(allErrors);
      setStatusMsg(`Upload complete: ${done} added, ${skipped} duplicate(s) skipped, ${failed} failed.`);
      await load();
    } catch (err: any) {
      setErrMsg(err.message || 'Upload failed.');
    } finally {
      setUploading(false);
    }
  };

  const activePack = packs.find((p) => p.id === selectedPackId) || legacyPacks.find((p) => p.id === selectedPackId);

  return (
    <div className="p-5 rounded-2xl bg-[#111827] border border-cyan-500/30 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <Cloud className="w-5 h-5 text-cyan-400" />
            <h3 className="text-base font-extrabold text-white">Supabase Cloud Image Pack Library</h3>
          </div>
          <p className="text-xs text-slate-400 mt-0.5">
            Bucket: <code className="text-cyan-300">{bucket}</code> · Prefix:{' '}
            <code className="text-cyan-300">image_pack/cloud_packs/</code> · Legacy preserved:{' '}
            <span className="text-white font-semibold">{legacyCount} images</span>
          </p>
        </div>
        <button
          onClick={load}
          disabled={loading}
          className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs text-slate-200 flex items-center gap-1.5 cursor-pointer"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          Refresh
        </button>
      </div>

      {!tablesReady && (
        <div className="p-3 rounded-xl bg-amber-500/10 border border-amber-500/40 text-xs text-amber-200">
          Supabase tables <code>cloud_image_packs</code> / <code>cloud_image_assets</code> are not yet initialized.
          Run <code>supabase/image_packs.sql</code> in Supabase SQL Editor to enable uploads (existing {legacyCount}{' '}
          legacy images remain safe and usable).
        </div>
      )}

      {errMsg && (
        <div className="p-2.5 rounded-xl bg-rose-500/10 border border-rose-500/40 text-xs text-rose-200 space-y-1">
          <div>{errMsg}</div>
          {uploadErrors.length > 1 && (
            <ul className="list-disc pl-4 text-[11px] text-rose-300/90 max-h-28 overflow-y-auto">
              {uploadErrors.slice(0, 15).map((e, i) => (
                <li key={i}>{e}</li>
              ))}
            </ul>
          )}
        </div>
      )}
      {statusMsg && (
        <div className="p-2.5 rounded-xl bg-emerald-500/10 border border-emerald-500/40 text-xs text-emerald-200 flex items-center gap-1.5">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{statusMsg}</span>
        </div>
      )}

      {/* Create New Cloud Pack */}
      <form onSubmit={handleCreatePack} className="grid grid-cols-1 md:grid-cols-4 gap-2">
        <input
          value={newName}
          onChange={(e) => setNewName(e.target.value)}
          placeholder="New pack name (e.g. Nether Mobs)"
          className="px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
        />
        <select
          value={newCategory}
          onChange={(e) => setNewCategory(e.target.value)}
          className="px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
        >
          {CATEGORIES.map((c) => (
            <option key={c} value={c}>
              Category: {c}
            </option>
          ))}
        </select>
        <input
          value={newDesc}
          onChange={(e) => setNewDesc(e.target.value)}
          placeholder="Optional description"
          className="px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
        />
        <button
          type="submit"
          disabled={!tablesReady || !newName.trim()}
          className="px-3 py-2 rounded-xl bg-cyan-500 hover:bg-cyan-400 disabled:opacity-40 text-slate-950 font-bold text-xs flex items-center justify-center gap-1.5 cursor-pointer"
        >
          <FolderPlus className="w-4 h-4" />
          Create Pack
        </button>
      </form>

      {/* Pack Cards */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
        {packs.map((pack) => (
          <div
            key={pack.id}
            onClick={() => setSelectedPackId(pack.id)}
            className={`p-3 rounded-xl border transition cursor-pointer ${
              selectedPackId === pack.id
                ? 'bg-cyan-500/10 border-cyan-400'
                : 'bg-[#0d111a] border-slate-800 hover:border-slate-600'
            }`}
          >
            <div className="flex items-start justify-between gap-2">
              {editingId === pack.id ? (
                <div className="flex gap-1 flex-1" onClick={(e) => e.stopPropagation()}>
                  <input
                    value={editingName}
                    onChange={(e) => setEditingName(e.target.value)}
                    className="flex-1 px-2 py-1 rounded bg-slate-900 border border-slate-600 text-xs text-white"
                  />
                  <button
                    onClick={() => handleRename(pack.id)}
                    className="px-2 py-1 rounded bg-cyan-500 text-slate-950 text-[11px] font-bold"
                  >
                    Save
                  </button>
                </div>
              ) : (
                <div>
                  <div className="text-sm font-bold text-white">{pack.name}</div>
                  <div className="text-[11px] text-slate-400">
                    {pack.category} · {pack.image_count} imgs · {fmtBytes(pack.total_bytes)}
                  </div>
                </div>
              )}
              <span
                className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                  pack.enabled ? 'bg-emerald-500/20 text-emerald-300' : 'bg-slate-700 text-slate-300'
                }`}
              >
                {pack.enabled ? 'ENABLED' : 'DISABLED'}
              </span>
            </div>
            <div className="flex items-center gap-2 mt-2.5" onClick={(e) => e.stopPropagation()}>
              <button
                onClick={() => handleToggle(pack)}
                className="px-2 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-[11px] text-slate-200 flex items-center gap-1"
              >
                <Power className="w-3 h-3" /> {pack.enabled ? 'Disable' : 'Enable'}
              </button>
              <button
                onClick={() => {
                  setEditingId(pack.id);
                  setEditingName(pack.name);
                }}
                className="px-2 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-[11px] text-slate-200 flex items-center gap-1"
              >
                <Pencil className="w-3 h-3" /> Rename
              </button>
              <button
                onClick={() => handleDeletePack(pack)}
                className="px-2 py-1 rounded-lg bg-rose-500/20 hover:bg-rose-500/30 text-[11px] text-rose-300 flex items-center gap-1 ml-auto"
              >
                <Trash2 className="w-3 h-3" /> Delete
              </button>
            </div>
          </div>
        ))}

        {legacyPacks.map((lp) => (
          <div
            key={lp.id}
            onClick={() => setSelectedPackId(lp.id)}
            className={`p-3 rounded-xl border transition cursor-pointer ${
              selectedPackId === lp.id
                ? 'bg-amber-500/10 border-amber-400'
                : 'bg-[#0d111a] border-slate-800 hover:border-slate-600'
            }`}
          >
            <div className="flex items-start justify-between gap-2">
              <div>
                <div className="text-sm font-bold text-white">{lp.name}</div>
                <div className="text-[11px] text-slate-400">
                  Existing Supabase · {lp.image_count} imgs · {fmtBytes(lp.total_bytes)}
                </div>
              </div>
              <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-amber-500/20 text-amber-300">
                PRESERVED
              </span>
            </div>
          </div>
        ))}
      </div>

      {/* Upload Dropzone for Selected Cloud Pack */}
      {selectedPackId && !selectedPackId.startsWith('legacy_') && (
        <label className="flex flex-col items-center justify-center p-4 border-2 border-dashed border-cyan-500/40 rounded-xl hover:border-cyan-400 cursor-pointer bg-[#0d111a]/60">
          <Upload className="w-5 h-5 text-cyan-400 mb-1" />
          <span className="text-xs font-bold text-white">
            Upload PNG / JPG / JPEG / WEBP or .ZIP package into selected pack
          </span>
          <span className="text-[11px] text-slate-400">
            ZIP files are unpacked automatically with duplicate SHA-256 detection (max 15 MB per image)
          </span>
          <input
            type="file"
            multiple
            accept=".zip,.png,.jpg,.jpeg,.webp,image/png,image/jpeg,image/webp"
            disabled={uploading}
            onChange={(e) => {
              handleUpload(e.target.files);
              e.currentTarget.value = '';
            }}
            className="hidden"
          />
        </label>
      )}

      {uploading && (
        <div className="space-y-1">
          <div className="flex justify-between text-[11px] text-slate-300">
            <span>
              Uploading: {progress.current} ({progress.filePct}%)
            </span>
            <span>
              {Math.min(progress.total, progress.done + progress.skipped + progress.failed)}/{progress.total}
            </span>
          </div>
          <div className="w-full h-2 rounded-full bg-slate-800 overflow-hidden">
            <div
              className="h-full bg-cyan-400 transition-all"
              style={{
                width: `${
                  progress.total
                    ? Math.min(
                        100,
                        Math.round(
                          ((progress.done + progress.skipped + progress.failed + progress.filePct / 100) /
                            progress.total) *
                            100
                        )
                      )
                    : 0
                }%`,
              }}
            />
          </div>
        </div>
      )}

      {/* Preview Grid for Selected Pack */}
      {activePack && (activePack.images || []).length > 0 && (
        <div className="space-y-2">
          <div className="flex items-center justify-between gap-2 text-xs text-slate-300 font-semibold">
            <div className="flex items-center gap-2">
              <ImageIcon className="w-4 h-4 text-cyan-400" />
              <span>
                Preview: {activePack.name} ({showAllPreviews ? activePack.images.length : Math.min(32, activePack.images.length)} of {activePack.images.length} shown)
              </span>
            </div>
            {activePack.images.length > 32 && (
              <button
                type="button"
                onClick={() => setShowAllPreviews((v) => !v)}
                className="text-[11px] text-cyan-300 hover:underline cursor-pointer"
              >
                {showAllPreviews ? 'Show first 32' : `Show all ${activePack.images.length}`}
              </button>
            )}
          </div>
          <div className="grid grid-cols-3 sm:grid-cols-5 md:grid-cols-8 gap-2">
            {(showAllPreviews ? activePack.images : activePack.images.slice(0, 32)).map((img: any) => (
              <div key={img.id} className="relative group rounded-lg overflow-hidden bg-slate-900 border border-slate-800">
                <img
                  src={api.cloudImagePreviewUrl(img.storage_key)}
                  alt={img.file_name}
                  loading="lazy"
                  className="w-full h-20 object-cover"
                />
                {!String(activePack.id).startsWith('legacy_') && (
                  <button
                    onClick={() => handleDeleteImage(activePack.id, img)}
                    title="Delete image"
                    className="absolute top-1 right-1 p-1 rounded bg-rose-600/90 text-white opacity-0 group-hover:opacity-100 transition cursor-pointer"
                  >
                    <Trash2 className="w-3 h-3" />
                  </button>
                )}
                <div className="px-1 py-0.5 text-[9px] text-slate-300 truncate">{img.file_name}</div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
};
