import React, { useState } from 'react';
import { Check, Clock, Globe, Mic, Play, Power, Search, Sparkles, Square, UploadCloud, Volume2, X } from 'lucide-react';
import { api } from '../api';
import { AgentState, ProjectItem, StudioSettings, VoiceConfig } from '../types';

interface LeftSidebarProps {
  agents: AgentState[];
  projects: ProjectItem[];
  settings: StudioSettings;
  voiceConfig?: VoiceConfig;
  galleryTab: 'gallery' | 'in_progress' | 'rejected';
  onGalleryTabChange: (tab: 'gallery' | 'in_progress' | 'rejected') => void;
  onSelectCategory: (cat: string) => void;
  onUpdateVoice: (updates: Record<string, any>) => Promise<void>;
  onRunPipeline: (customTopic?: string) => void;
  onCancelAll: () => void;
  onToggleAutoMode: () => void;
  onApprove: (projectId: string) => void;
  onReject: (projectId: string) => void;
  onToggleManualGate: () => void;
  running: boolean;
}

const CAT_ICONS: Record<string, string> = {
  'Minecraft Mysteries': '👻',
  'Minecraft Lores': '📜',
  'Gaming Facts': '🔬',
  'Shocking Experiments': '⚡',
  'Horror Lore': '💀',
};

export const LeftSidebar: React.FC<LeftSidebarProps> = ({
  agents,
  projects,
  settings,
  voiceConfig,
  galleryTab,
  onGalleryTabChange,
  onSelectCategory,
  onUpdateVoice,
  onRunPipeline,
  onCancelAll,
  onToggleAutoMode,
  onApprove,
  onReject,
  onToggleManualGate,
  running,
}) => {
  const [customTopic, setCustomTopic] = useState('');
  const [testingVoice, setTestingVoice] = useState(false);
  const [previewUrl, setPreviewUrl] = useState('');
  const [cancelling, setCancelling] = useState(false);
  const [togglingAuto, setTogglingAuto] = useState(false);
  const [hrInspecting, setHrInspecting] = useState(false);
  const [hrMessage, setHrMessage] = useState('');

  const mira = agents.find((a) => a.name === 'Mira');
  const nova = agents.find((a) => a.name === 'Nova');
  const echo = agents.find((a) => a.name === 'Echo');
  const kairo = agents.find((a) => a.name === 'Kairo');
  const pixel = agents.find((a) => a.name === 'Pixel');
  const omar = agents.find((a) => a.name === 'Omar');
  const atlas = agents.find((a) => a.name === 'Atlas');

  const handleRunHrInspect = async () => {
    setHrInspecting(true);
    setHrMessage('');
    try {
      const res = await api.runHrInspection();
      setHrMessage(res?.max_calibrated ? 'HR Mira calibrated Max & upgraded team skills ✓' : 'HR Mira audited & upgraded all experts ✓');
    } catch {
      setHrMessage('HR audit failed — check backend');
    } finally {
      setHrInspecting(false);
    }
  };

  const handleTestVoice = async () => {
    setTestingVoice(true);
    try {
      const res = await fetch('/api/voice/preview', { method: 'POST' });
      if (res.ok) {
        const blob = await res.blob();
        const url = URL.createObjectURL(blob);
        setPreviewUrl(url);
        const audio = new Audio(url);
        audio.play().catch(() => {});
      }
    } finally {
      setTestingVoice(false);
    }
  };

  const pendingAction =
    projects.find((p) => p.status === 'script_pending') ||
    projects.find((p) => p.status === 'director_review') ||
    projects.find((p) => p.status === 'gallery');

  const galleryCount = projects.filter((p) => p.status === 'gallery' || p.status === 'published').length;
  const inProgressCount = projects.filter(
    (p) => !['gallery', 'published', 'rejected'].includes(p.status)
  ).length;
  const rejectedCount = projects.filter((p) => p.status === 'rejected').length;

  return (
    <aside className="w-72 shrink-0 flex flex-col gap-3">
      {/* Topic Category Selector + Generate Trigger */}
      <div className="rounded-2xl bg-[#151b2b] border border-slate-800 p-3.5 shadow-lg">
        <div className="flex items-center justify-between mb-2">
          <span className="text-[11px] font-bold uppercase tracking-wider text-slate-400">
            Niche / Categories
          </span>
          <button
            onClick={onToggleManualGate}
            className={`text-[10px] px-2 py-0.5 rounded-full font-semibold cursor-pointer border ${
              settings.manual_approval_gate
                ? 'bg-amber-500/20 text-amber-300 border-amber-500/40'
                : 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30'
            }`}
            title="Toggle whether Max/Omar pause for your manual Approve/Reject"
          >
            {settings.manual_approval_gate ? 'Manual Gate ON' : 'Full Auto Mode'}
          </button>
        </div>

        <div className="grid grid-cols-2 gap-1.5 mb-3">
          {(settings.active_categories || []).map((cat) => {
            const active = settings.selected_category === cat;
            return (
              <button
                key={cat}
                onClick={() => onSelectCategory(cat)}
                className={`flex items-center gap-1.5 px-2.5 py-1.5 rounded-xl text-[11px] font-semibold transition-all cursor-pointer truncate ${
                  active
                    ? 'bg-amber-500/20 text-amber-200 ring-1 ring-amber-400/60'
                    : 'bg-[#1c2438] text-slate-300 hover:bg-[#232d45]'
                }`}
              >
                <span>{CAT_ICONS[cat] || '🎬'}</span>
                <span className="truncate">{cat}</span>
              </button>
            );
          })}
        </div>

        <div className="flex gap-1.5 mb-2.5">
          <input
            value={customTopic}
            onChange={(e) => setCustomTopic(e.target.value)}
            placeholder="Optional custom Hindi topic..."
            className="w-full px-2.5 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700/80 text-xs text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-amber-400"
          />
        </div>

        <button
          disabled={running}
          onClick={() => {
            onRunPipeline(customTopic);
            setCustomTopic('');
          }}
          className="w-full py-2 rounded-xl bg-gradient-to-r from-amber-500 to-orange-500 hover:from-amber-400 hover:to-orange-400 disabled:opacity-50 text-slate-950 font-bold text-xs flex items-center justify-center gap-1.5 shadow cursor-pointer transition-all"
        >
          {running ? (
            <>
              <Sparkles className="w-3.5 h-3.5 animate-spin" />
              <span>Agents Working...</span>
            </>
          ) : (
            <>
              <Play className="w-3.5 h-3.5 fill-current" />
              <span>Create Next Hindi Short</span>
            </>
          )}
        </button>

        {/* Cancel All Employee Tasks + Auto ON/OFF Toggle */}
        <div className="flex flex-col gap-1.5 mt-2">
          <button
            type="button"
            disabled={cancelling}
            onClick={async () => {
              setCancelling(true);
              try {
                await onCancelAll();
              } finally {
                setCancelling(false);
              }
            }}
            className="w-full py-1.5 rounded-xl bg-rose-600/85 hover:bg-rose-500 disabled:opacity-50 text-white font-bold text-xs flex items-center justify-center gap-1.5 shadow cursor-pointer transition-all"
            title="Cancel all running tasks across every employee immediately"
          >
            <Square className="w-3 h-3 fill-current" />
            <span>{cancelling ? 'Cancelling All Tasks...' : 'Cancel All Employee Tasks'}</span>
          </button>

          <button
            type="button"
            disabled={togglingAuto}
            onClick={async () => {
              setTogglingAuto(true);
              try {
                await onToggleAutoMode();
              } finally {
                setTogglingAuto(false);
              }
            }}
            className={`w-full py-1.5 px-3 rounded-xl font-bold text-xs flex items-center justify-between border cursor-pointer transition-all ${
              settings.auto_continuous_mode
                ? 'bg-emerald-500/20 hover:bg-emerald-500/30 border-emerald-400/60 text-emerald-200'
                : 'bg-[#1c2438] hover:bg-[#232d45] border-slate-700 text-slate-300'
            }`}
            title="ON: Employees keep creating videos continuously (even after rejection/completion). OFF: Stops all auto tasks and stops on cancel or after completion."
          >
            <span className="flex items-center gap-1.5">
              <Power className="w-3.5 h-3.5" />
              <span>Auto Continuous Mode</span>
            </span>
            <span
              className={`px-2 py-0.5 rounded-full text-[10px] font-extrabold ${
                settings.auto_continuous_mode
                  ? 'bg-emerald-400 text-slate-950 animate-pulse'
                  : 'bg-slate-700 text-slate-300'
              }`}
            >
              {settings.auto_continuous_mode ? 'ON' : 'OFF'}
            </span>
          </button>
        </div>

        {/* Manual Admin Override Approve / Reject buttons matching the video */}
        <div className="grid grid-cols-2 gap-2 mt-2.5 pt-2.5 border-t border-slate-800/80">
          <button
            disabled={!pendingAction || (pendingAction.status !== 'script_pending' && pendingAction.status !== 'director_review')}
            onClick={() => pendingAction && onApprove(pendingAction.id)}
            className="py-1.5 rounded-lg bg-emerald-600/85 hover:bg-emerald-500 disabled:opacity-35 text-white text-xs font-bold flex items-center justify-center gap-1 cursor-pointer transition-colors"
          >
            <Check className="w-3.5 h-3.5" />
            <span>Approve</span>
          </button>
          <button
            disabled={!pendingAction || pendingAction.status === 'rejected'}
            onClick={() => pendingAction && onReject(pendingAction.id)}
            className="py-1.5 rounded-lg bg-rose-600/85 hover:bg-rose-500 disabled:opacity-35 text-white text-xs font-bold flex items-center justify-center gap-1 cursor-pointer transition-colors"
          >
            <X className="w-3.5 h-3.5" />
            <span>Reject</span>
          </button>
        </div>
      </div>

      {/* VOICE CHANGER (Hinglish Voice + Pitch + Speed + Preset) */}
      {voiceConfig && (
        <div className="rounded-2xl bg-[#151b2b] border border-slate-800 p-3.5 shadow-lg space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-bold uppercase tracking-wider text-amber-400 flex items-center gap-1.5">
              <Mic className="w-3.5 h-3.5" />
              Hinglish Voice Changer
            </span>
            <button
              type="button"
              disabled={testingVoice}
              onClick={handleTestVoice}
              className="px-2 py-0.5 rounded-lg bg-amber-500/20 hover:bg-amber-500/35 text-amber-300 text-[10px] font-bold flex items-center gap-1 cursor-pointer"
            >
              <Volume2 className="w-3 h-3" />
              {testingVoice ? 'Testing...' : 'Test Voice'}
            </button>
          </div>

          <select
            value={voiceConfig.voice_name}
            onChange={(e) => onUpdateVoice({ voice_name: e.target.value })}
            className="w-full px-2.5 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-[11px] text-white"
          >
            {voiceConfig.catalog.map((v) => (
              <option key={v.id} value={v.id}>
                {v.label}
              </option>
            ))}
          </select>

          <select
            value={voiceConfig.voice_preset}
            onChange={(e) => onUpdateVoice({ voice_preset: e.target.value })}
            className="w-full px-2.5 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-[11px] text-white"
          >
            {Object.entries(voiceConfig.presets).map(([k, p]) => (
              <option key={k} value={k}>
                Preset: {p.label}
              </option>
            ))}
          </select>

          <div className="grid grid-cols-2 gap-2 text-[10px] text-slate-400">
            <label>
              Pitch: <b className="text-white">{voiceConfig.pitch_semitones > 0 ? `+${voiceConfig.pitch_semitones}` : voiceConfig.pitch_semitones} st</b>
              <input
                type="range"
                min="-6"
                max="6"
                step="0.5"
                value={voiceConfig.pitch_semitones}
                onChange={(e) => onUpdateVoice({ voice_pitch_semitones: Number(e.target.value) })}
                className="w-full accent-amber-500"
              />
            </label>
            <label>
              Speed: <b className="text-white">{voiceConfig.speed.toFixed(2)}x</b>
              <input
                type="range"
                min="0.85"
                max="1.35"
                step="0.02"
                value={voiceConfig.speed}
                onChange={(e) => onUpdateVoice({ voice_speed: Number(e.target.value) })}
                className="w-full accent-amber-500"
              />
            </label>
          </div>

          {previewUrl && <audio src={previewUrl} controls className="w-full h-7" />}

          {/* Vex Final Video Editor Speed Setting */}
          <div className="pt-2.5 border-t border-slate-800 space-y-1.5">
            <div className="flex items-center justify-between text-[10.5px]">
              <span className="font-bold text-purple-300 uppercase tracking-wider">Final Video Editor Speed (Vex)</span>
              <span className="font-extrabold text-white">{Number(settings.video_speed ?? 1.0).toFixed(2)}x</span>
            </div>
            <input
              type="range"
              min="0.85"
              max="1.50"
              step="0.05"
              value={Number(settings.video_speed ?? 1.0)}
              onChange={(e) => onUpdateVoice({ video_speed: Number(e.target.value) })}
              className="w-full accent-purple-500"
            />
            <div className="flex gap-1">
              {[0.9, 1.0, 1.15, 1.25, 1.4].map((spd) => (
                <button
                  key={spd}
                  type="button"
                  onClick={() => onUpdateVoice({ video_speed: spd })}
                  className={`flex-1 py-0.5 rounded text-[9.5px] font-bold cursor-pointer ${
                    Math.abs(Number(settings.video_speed ?? 1.0) - spd) < 0.02
                      ? 'bg-purple-500 text-white'
                      : 'bg-[#0d111a] text-slate-400 hover:text-white border border-slate-800'
                  }`}
                >
                  {spd.toFixed(2).replace(/\.00$/, '.0')}x
                </button>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* HR MIRA, RESEARCHERS, COACH & WEB SCOUT */}
      <div className="rounded-2xl bg-[#151b2b] border border-slate-800 p-3.5 shadow-lg">
        <div className="flex items-center justify-between gap-1.5 mb-2.5">
          <div className="flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wider text-slate-400">
            <Search className="w-3.5 h-3.5 text-cyan-400" />
            <span>HR Coach, Team & Scout</span>
          </div>
          <button
            onClick={handleRunHrInspect}
            disabled={hrInspecting}
            className="px-2 py-0.5 rounded-lg bg-rose-600/20 hover:bg-rose-600/35 border border-rose-500/40 text-rose-300 text-[10px] font-bold transition-all cursor-pointer disabled:opacity-50"
            title="Send Roaming HR Mira to inspect and upgrade all employees' skills"
          >
            {hrInspecting ? 'Auditing...' : 'HR Coach All'}
          </button>
        </div>
        {hrMessage && (
          <div className="mb-2 px-2 py-1 rounded-lg bg-rose-950/50 border border-rose-500/30 text-[10px] text-rose-200">
            {hrMessage}
          </div>
        )}
        <div className="space-y-2">
          {[mira, kairo, nova, echo, pixel].map(
            (ag) =>
              ag && (
                <div key={ag.name} className="p-2.5 rounded-xl bg-[#1a2236] border border-slate-800/80">
                  <div className="flex items-center justify-between mb-1 gap-1">
                    <span className="text-xs font-bold text-slate-100 flex items-center gap-1">
                      {ag.name === 'Pixel' && <Globe className="w-3 h-3 text-teal-400" />}
                      {ag.name === 'Mira' && <Sparkles className="w-3 h-3 text-rose-400" />}
                      {ag.name}
                    </span>
                    <div className="flex items-center gap-1">
                      {typeof ag.skill_score === 'number' && (
                        <span className="px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-300 text-[9.5px] font-bold">
                          {ag.skill_score}%
                        </span>
                      )}
                      <span
                        className={`px-2 py-0.5 rounded-full text-[10px] font-semibold ${
                          ag.name === 'Mira'
                            ? 'bg-rose-500/20 text-rose-300'
                            : ag.name === 'Pixel'
                            ? 'bg-teal-500/15 text-teal-300'
                            : ag.name === 'Kairo'
                            ? 'bg-sky-500/20 text-sky-300'
                            : 'bg-cyan-500/15 text-cyan-300'
                        }`}
                      >
                        {ag.badge_text || ag.role}
                      </span>
                    </div>
                  </div>
                  <p className="text-[11px] text-slate-400 leading-snug line-clamp-2">{ag.status_text}</p>
                </div>
              )
          )}
        </div>
      </div>

      {/* DIRECTOR - OMAR */}
      <div className="rounded-2xl bg-[#151b2b] border border-slate-800 p-3.5 shadow-lg">
        <div className="text-[11px] font-bold uppercase tracking-wider text-amber-400 mb-1.5">
          Director - Omar
        </div>
        <div className="p-2.5 rounded-xl bg-[#1a2236] border border-amber-500/20">
          <div className="text-xs font-semibold text-slate-100">
            {omar?.status_text || 'Waiting for a video'}
          </div>
          <div className="text-[10.5px] text-slate-400 mt-0.5">
            Finished videos are reviewed here before Gallery & Auto-Publish
          </div>
        </div>
      </div>

      {/* YT PUBLISHER & SEO - ATLAS */}
      <div className="rounded-2xl bg-[#151b2b] border border-slate-800 p-3.5 shadow-lg">
        <div className="flex items-center justify-between gap-1.5 mb-1.5">
          <div className="flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wider text-red-400">
            <UploadCloud className="w-3.5 h-3.5" />
            <span>Publisher · Atlas</span>
          </div>
          <div className="flex items-center gap-1">
            {typeof atlas?.skill_score === 'number' && (
              <span className="px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-300 text-[9.5px] font-bold">
                {atlas.skill_score}%
              </span>
            )}
            <span className="px-2 py-0.5 rounded-full bg-red-500/20 text-red-300 text-[10px] font-semibold">
              {atlas?.badge_text || 'SEO & Timing'}
            </span>
          </div>
        </div>
        <div className="p-2.5 rounded-xl bg-[#1a2236] border border-red-500/20">
          <div className="text-xs font-semibold text-slate-100">
            {atlas?.status_text || 'Ready to optimize SEO & publish on active time'}
          </div>
          <div className="text-[10.5px] text-slate-400 mt-0.5 flex items-center gap-1">
            <Clock className="w-3 h-3 text-red-300 shrink-0" />
            <span>Applies Title/Tags/Keywords & uploads Public or Scheduled at Peak</span>
          </div>
        </div>
      </div>

      {/* Bottom Queue Tabs */}
      <div className="grid grid-cols-3 gap-1 bg-[#151b2b] border border-slate-800 p-1 rounded-xl mt-auto">
        {[
          { id: 'gallery' as const, label: 'Gallery', cnt: galleryCount },
          { id: 'in_progress' as const, label: 'In progress', cnt: inProgressCount },
          { id: 'rejected' as const, label: 'Rejected', cnt: rejectedCount },
        ].map((tab) => (
          <button
            key={tab.id}
            onClick={() => onGalleryTabChange(tab.id)}
            className={`py-1.5 px-1 rounded-lg text-[10.5px] font-semibold transition-all cursor-pointer ${
              galleryTab === tab.id
                ? 'bg-slate-800 text-white shadow'
                : 'text-slate-400 hover:text-slate-200'
            }`}
          >
            {tab.label} <span className="text-slate-500">{tab.cnt}</span>
          </button>
        ))}
      </div>
    </aside>
  );
};
