import React, { useEffect, useState } from 'react';
import { FolderOpen, Search, Sparkles, Upload } from 'lucide-react';
import { api } from '../api';
import { ImageAsset, ImagePack } from '../types';
import { CloudImagePackLibrary } from './CloudImagePackLibrary';

const EMOTIONS = [
  { id: '', label: 'All Emotions' },
  { id: 'shocked', label: '😱 Shocked' },
  { id: 'curious', label: '🤔 Curious' },
  { id: 'scared', label: '💀 Scared' },
  { id: 'crying', label: '😭 Crying' },
  { id: 'laughing', label: '😂 Laughing' },
  { id: 'evil', label: '😈 Evil' },
  { id: 'cool', label: '😎 Cool' },
  { id: 'money', label: '🤑 Money' },
  { id: 'angry', label: '😡 Angry' },
  { id: 'confused', label: '🤨 Confused' },
];

const MC_CATEGORIES = [
  { id: '', label: 'All Types' },
  { id: 'mob', label: '🐾 Mobs' },
  { id: 'structure', label: '🏰 Structures' },
  { id: 'biome', label: '🌲 Biomes' },
  { id: 'tool', label: '⚔️ Tools / Armor' },
  { id: 'item', label: '💎 Items / Blocks' },
  { id: 'meme', label: '🎭 Memes' },
  { id: 'character', label: '🧑 Main Char' },
];

export const ImagePackView: React.FC = () => {
  const [packs, setPacks] = useState<ImagePack[]>([]);
  const [summary, setSummary] = useState({ total_images: 0, analyzed_images: 0, total_mb: 0 });
  const [images, setImages] = useState<ImageAsset[]>([]);
  const [folderPath, setFolderPath] = useState('');
  const [emotion, setEmotion] = useState('');
  const [mcCategory, setMcCategory] = useState('');
  const [query, setQuery] = useState('');
  const [scoutText, setScoutText] = useState('');
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');

  const loadAll = async () => {
    const p = await api.getPacks();
    setPacks(p.packs || []);
    setSummary({ total_images: p.total_images, analyzed_images: p.analyzed_images, total_mb: p.total_mb });
    const im = await api.getImages({ emotion, mc_category: mcCategory, q: query, limit: 160 });
    setImages(im.images || []);
  };

  useEffect(() => {
    loadAll().catch(() => {});
  }, [emotion, mcCategory]);

  const handleIdentifyAndDownload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!scoutText.trim()) return;
    setBusy(true);
    setMsg('Scanning Minecraft mobs, structures, biomes & tools vs your Image Pack...');
    try {
      const res = await api.identifyAndDownloadMC(scoutText.trim());
      setMsg(
        `Identified ${res.subjects.length} Minecraft subject(s): ${res.present_in_pack.length} already in pack, ${res.downloaded.length} newly downloaded & tagged!`
      );
      setScoutText('');
      await loadAll();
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
    setMsg('Scanning folder & building lightweight thumbnail index...');
    try {
      await api.linkImageFolder(folderPath.trim());
      setMsg('Folder linked! Now click "Analyze with Vision AI" to tag all emotions & keywords.');
      setFolderPath('');
      await loadAll();
    } catch (err: any) {
      setMsg(`Error: ${err.message}`);
    } finally {
      setBusy(false);
    }
  };

  const handleUploadFiles = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    setBusy(true);
    setMsg(`Uploading ${files.length} file(s)...`);
    try {
      const fd = new FormData();
      fd.append('pack_name', 'Uploaded Pack');
      Array.from(files).forEach((f) => fd.append('files', f));
      await api.uploadImagePack(fd);
      setMsg('Upload indexed! Run Vision AI analysis to tag emotions.');
      await loadAll();
    } catch (err: any) {
      setMsg(`Error: ${err.message}`);
    } finally {
      setBusy(false);
    }
  };

  const handleAnalyzeBatch = async (forceVision = false) => {
    setBusy(true);
    setMsg(
      forceVision
        ? 'Re-scanning all images with real Vision AI to identify your Main Character & Minecraft scenes...'
        : 'Running Vision AI across unanalyzed Image Package items...'
    );
    try {
      const res = await api.analyzeImages('', 120, forceVision);
      setMsg(`Vision AI analyzed ${res.analyzed_now} images (${res.remaining} remaining).`);
      await loadAll();
    } catch (err: any) {
      setMsg(`Error: ${err.message}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="p-5 max-w-7xl mx-auto space-y-5">
      <CloudImagePackLibrary />
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-xl font-extrabold text-white">Images Package Library</h2>
          <p className="text-xs text-slate-400">
            Supports 100s of MB+! Link your local images folder directly (zero copy overhead) or upload a ZIP / image batch.
          </p>
        </div>
        <div className="flex items-center gap-3 text-xs">
          <div className="px-3 py-1.5 rounded-xl bg-[#151b2b] border border-slate-800">
            Total: <span className="font-bold text-white">{summary.total_images}</span> images ({summary.total_mb} MB)
          </div>
          <div className="px-3 py-1.5 rounded-xl bg-[#151b2b] border border-slate-800">
            Vision Tagged: <span className="font-bold text-emerald-400">{summary.analyzed_images}</span>
          </div>
          <button
            disabled={busy || summary.total_images === 0}
            onClick={() => handleAnalyzeBatch(false)}
            className="px-3.5 py-2 rounded-xl bg-amber-500 hover:bg-amber-400 disabled:opacity-40 text-slate-950 font-bold flex items-center gap-1.5 cursor-pointer"
          >
            <Sparkles className="w-3.5 h-3.5" />
            Analyze Pending
          </button>
          <button
            disabled={busy || summary.total_images === 0}
            onClick={() => handleAnalyzeBatch(true)}
            className="px-3.5 py-2 rounded-xl bg-cyan-500/20 hover:bg-cyan-500/30 border border-cyan-500/40 disabled:opacity-40 text-cyan-200 font-bold flex items-center gap-1.5 cursor-pointer"
          >
            <Sparkles className="w-3.5 h-3.5" />
            Re-Analyze All (Vision AI)
          </button>
        </div>
      </div>

      {msg && (
        <div className="px-4 py-2.5 rounded-xl bg-slate-800/80 border border-slate-700 text-xs text-amber-200">
          {msg}
        </div>
      )}

      {/* Two Ingestion Methods */}
      <div className="grid md:grid-cols-2 gap-4">
        <form onSubmit={handleLinkFolder} className="rounded-2xl bg-[#151b2b] border border-slate-800 p-4 space-y-3">
          <div className="flex items-center gap-2 text-sm font-bold text-white">
            <FolderOpen className="w-4 h-4 text-amber-400" />
            <span>Link Local Images Folder (Best for 500MB+ Packs)</span>
          </div>
          <p className="text-[11px] text-slate-400">
            Paste the full Windows path to your folder (e.g. <code>C:\Users\sansk\Downloads\MyImagesPack</code>). Instant indexing without duplicating hundreds of MB.
          </p>
          <div className="flex gap-2">
            <input
              value={folderPath}
              onChange={(e) => setFolderPath(e.target.value)}
              placeholder="C:\path\to\your\images-package"
              className="flex-1 px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white focus:outline-none focus:border-amber-400"
            />
            <button
              disabled={busy}
              type="submit"
              className="px-4 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-xs font-bold text-white cursor-pointer"
            >
              Link & Scan
            </button>
          </div>
        </form>

        <label className="rounded-2xl bg-[#151b2b] border border-dashed border-slate-700 hover:border-amber-500/60 p-4 flex flex-col justify-center items-center text-center cursor-pointer transition-colors">
          <Upload className="w-6 h-6 text-amber-400 mb-2" />
          <span className="text-sm font-bold text-white">Upload ZIP Archive or Multiple Images</span>
          <span className="text-[11px] text-slate-400 mt-1">
            Drop or click to upload .zip packages or .png / .jpg / .webp files
          </span>
          <input
            type="file"
            multiple
            accept=".zip,image/*"
            className="hidden"
            onChange={(e) => handleUploadFiles(e.target.files)}
          />
        </label>
      </div>

      {/* Linked Packs Summary */}
      {packs.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {packs.map((pk) => (
            <div key={pk.id} className="px-3 py-1.5 rounded-xl bg-[#161d2e] border border-slate-800 text-xs flex items-center gap-2">
              <span className="font-bold text-white">{pk.name}</span>
              <span className="text-slate-400">
                {pk.analyzed_images}/{pk.total_images} analyzed
              </span>
              <span className="text-[10px] text-slate-500 truncate max-w-[200px]">{pk.folder_path}</span>
            </div>
          ))}
        </div>
      )}

      {/* Identify & Auto-Download Missing Minecraft Mobs / Structures / Biomes / Tools */}
      <form onSubmit={handleIdentifyAndDownload} className="rounded-2xl bg-[#151b2b] border border-cyan-500/30 p-4 space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="text-sm font-bold text-cyan-300 flex items-center gap-1.5">
            <Sparkles className="w-4 h-4" />
            <span>Minecraft Asset Identifier & Auto-Downloader (Mobs, Structures, Biomes, Tools)</span>
          </div>
          <span className="text-[11px] text-slate-400">Matches Image Pack first · Downloads missing Minecraft PNGs automatically</span>
        </div>
        <div className="flex gap-2">
          <input
            value={scoutText}
            onChange={(e) => setScoutText(e.target.value)}
            placeholder="Enter words or script line (e.g. ghast, abandoned mineshaft, enderman, diamond pickaxe, ancient city)"
            className="flex-1 px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white focus:outline-none focus:border-cyan-400"
          />
          <button
            disabled={busy || !scoutText.trim()}
            type="submit"
            className="px-4 py-2 rounded-xl bg-cyan-500 hover:bg-cyan-400 disabled:opacity-40 text-slate-950 font-bold text-xs cursor-pointer"
          >
            Identify & Download
          </button>
        </div>
      </form>

      {/* Search & Filter by Minecraft Type & Emotion */}
      <div className="space-y-2">
        <div className="flex flex-wrap gap-1.5">
          {MC_CATEGORIES.map((mc) => (
            <button
              key={mc.id || 'all'}
              onClick={() => setMcCategory(mc.id)}
              className={`px-2.5 py-1.5 rounded-xl text-[11px] font-semibold cursor-pointer ${
                mcCategory === mc.id
                  ? 'bg-cyan-500 text-slate-950 font-bold'
                  : 'bg-[#151b2b] text-slate-300 hover:bg-slate-800 border border-slate-800'
              }`}
            >
              {mc.label}
            </button>
          ))}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="relative flex-1 min-w-[220px]">
            <Search className="w-3.5 h-3.5 text-slate-500 absolute left-3 top-2.5" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && loadAll()}
              placeholder="Search images by mob, structure, biome, tool, or filename..."
              className="w-full pl-9 pr-3 py-2 rounded-xl bg-[#151b2b] border border-slate-800 text-xs text-white focus:outline-none focus:border-amber-400"
            />
          </div>
          <div className="flex flex-wrap gap-1.5">
            {EMOTIONS.map((em) => (
              <button
                key={em.id}
                onClick={() => setEmotion(em.id)}
                className={`px-2.5 py-1.5 rounded-xl text-[11px] font-semibold cursor-pointer ${
                  emotion === em.id
                    ? 'bg-amber-500 text-slate-950 font-bold'
                    : 'bg-[#151b2b] text-slate-300 hover:bg-slate-800'
                }`}
              >
                {em.label}
              </button>
            ))}
          </div>
        </div>
      </div>

      {/* Indexed Image Grid */}
      <div className="grid grid-cols-2 sm:grid-cols-4 md:grid-cols-6 gap-3">
        {images.map((im) => (
          <div key={im.id} className="rounded-xl bg-[#151b2b] border border-slate-800 overflow-hidden flex flex-col">
            <div className="aspect-square bg-[#0b0f18] relative">
              <img src={`/api/media/image/${im.id}`} alt={im.file_name} className="w-full h-full object-contain p-1" loading="lazy" />
              {((im.mc_category && im.mc_category !== 'other') || (im.asset_role && im.asset_role !== 'other')) && (
                <span
                  className={`absolute top-1.5 left-1.5 px-1.5 py-0.5 rounded text-[9px] font-bold uppercase ${
                    im.asset_role === 'main_character'
                      ? 'bg-amber-400 text-slate-950'
                      : im.asset_role === 'meme_reaction'
                      ? 'bg-rose-500 text-white'
                      : im.asset_role === 'character_sheet'
                      ? 'bg-purple-500/90 text-white'
                      : 'bg-cyan-500/90 text-slate-950'
                  }`}
                >
                  {im.asset_role === 'main_character'
                    ? 'Main Char'
                    : im.asset_role === 'meme_reaction'
                    ? 'Meme'
                    : im.asset_role === 'character_sheet'
                    ? 'Sheet'
                    : im.mc_category && im.mc_category !== 'other'
                    ? im.mc_category
                    : im.asset_role?.replace('minecraft_', 'MC ')}
                </span>
              )}
              <span
                className={`absolute top-1.5 right-1.5 px-1.5 py-0.5 rounded text-[9px] font-bold ${
                  im.analysis_source === 'vision_ai'
                    ? 'bg-emerald-500/85 text-slate-950'
                    : 'bg-slate-900/80 text-slate-300'
                }`}
              >
                {im.analysis_source === 'vision_ai' ? 'Vision AI' : im.analyzed ? 'Meta' : 'Pending'}
              </span>
            </div>
            <div className="p-2 flex-1 flex flex-col justify-between gap-1">
              <div className="text-[11px] font-semibold text-white line-clamp-2" title={im.caption}>
                {im.caption || im.file_name}
              </div>
              <div className="flex flex-wrap gap-1">
                {im.emotions.slice(0, 2).map((e) => (
                  <span key={e} className="px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-300 text-[9.5px] font-semibold">
                    {e}
                  </span>
                ))}
              </div>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
};
