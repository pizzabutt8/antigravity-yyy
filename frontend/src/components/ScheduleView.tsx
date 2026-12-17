import React, { useEffect, useState } from 'react';
import { CalendarClock, Save } from 'lucide-react';
import { api } from '../api';
import { ScheduleConfig, StudioSettings } from '../types';

interface ScheduleViewProps {
  settings: StudioSettings;
  onSettingsUpdated: () => void;
}

export const ScheduleView: React.FC<ScheduleViewProps> = ({ settings, onSettingsUpdated }) => {
  const [sched, setSched] = useState<ScheduleConfig | null>(null);
  const [captionMode, setCaptionMode] = useState(settings.caption_script_mode);
  const [cleanupRejected, setCleanupRejected] = useState(settings.auto_cleanup_rejected);
  const [msg, setMsg] = useState('');

  useEffect(() => {
    api.getSchedule().then(setSched).catch(() => {});
  }, []);

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!sched) return;
    const saved = await api.saveSchedule({
      enabled: Boolean(sched.enabled),
      daily_time_local: sched.daily_time_local,
      timezone: sched.timezone,
      privacy_status: sched.privacy_status,
      auto_approve_scripts: Boolean(sched.auto_approve_scripts),
      auto_publish: Boolean(sched.auto_publish),
      min_director_score: Number(sched.min_director_score),
      categories: sched.categories,
    });
    await api.updateSettings({
      caption_script_mode: captionMode,
      auto_cleanup_rejected: cleanupRejected,
    });
    setSched(saved);
    onSettingsUpdated();
    setMsg(`Saved! Next daily run: ${saved.next_run_at || 'Scheduler paused'}`);
  };

  if (!sched) return <div className="p-6 text-xs text-slate-400">Loading schedule...</div>;

  return (
    <form onSubmit={handleSave} className="p-5 max-w-3xl mx-auto space-y-5">
      <div>
        <h2 className="text-xl font-extrabold text-white flex items-center gap-2">
          <CalendarClock className="w-5 h-5 text-emerald-400" />
          Daily Automated Production & YouTube Publishing
        </h2>
        <p className="text-xs text-slate-400">
          Runs Nova → Echo → Max → Mika/Rio → ElevenLabs + Parkour Edit → Omar → YouTube upload automatically every single day.
        </p>
      </div>

      {msg && <div className="px-4 py-2 rounded-xl bg-emerald-500/15 border border-emerald-500/30 text-xs text-emerald-200">{msg}</div>}

      <div className="rounded-2xl bg-[#151b2b] border border-slate-800 p-5 space-y-4">
        <label className="flex items-center justify-between cursor-pointer">
          <div>
            <div className="text-sm font-bold text-white">Enable Daily Autonomous Schedule</div>
            <div className="text-[11px] text-slate-400">Automatically researches, generates, edits, and publishes 1 Hindi Short daily</div>
          </div>
          <input
            type="checkbox"
            checked={Boolean(sched.enabled)}
            onChange={(e) => setSched({ ...sched, enabled: e.target.checked })}
            className="w-5 h-5 accent-emerald-500"
          />
        </label>

        <div className="grid sm:grid-cols-3 gap-3 pt-2 border-t border-slate-800">
          <div>
            <label className="text-[11px] font-semibold text-slate-400 block mb-1">Daily Trigger Time</label>
            <input
              type="time"
              value={sched.daily_time_local}
              onChange={(e) => setSched({ ...sched, daily_time_local: e.target.value })}
              className="w-full px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
            />
          </div>
          <div>
            <label className="text-[11px] font-semibold text-slate-400 block mb-1">Timezone</label>
            <input
              value={sched.timezone}
              onChange={(e) => setSched({ ...sched, timezone: e.target.value })}
              className="w-full px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
            />
          </div>
          <div>
            <label className="text-[11px] font-semibold text-slate-400 block mb-1">YouTube Privacy</label>
            <select
              value={sched.privacy_status}
              onChange={(e) => setSched({ ...sched, privacy_status: e.target.value })}
              className="w-full px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
            >
              <option value="public">Public (Immediate)</option>
              <option value="unlisted">Unlisted</option>
              <option value="private">Private</option>
            </select>
          </div>
        </div>

        <div className="grid sm:grid-cols-2 gap-3 pt-2 border-t border-slate-800">
          <div>
            <label className="text-[11px] font-semibold text-slate-400 block mb-1">Caption Script Style</label>
            <select
              value={captionMode}
              onChange={(e) => setCaptionMode(e.target.value as any)}
              className="w-full px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
            >
              <option value="hinglish">Hinglish Roman (Guys kya Herobrine...)</option>
              <option value="devanagari">Devanagari Hindi (क्या Herobrine सच में...)</option>
            </select>
          </div>
          <div>
            <label className="text-[11px] font-semibold text-slate-400 block mb-1">
              Director Omar Minimum Pass Score (1–10)
            </label>
            <input
              type="number"
              step="0.5"
              min="1"
              max="10"
              value={sched.min_director_score}
              onChange={(e) => setSched({ ...sched, min_director_score: Number(e.target.value) })}
              className="w-full px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
            />
          </div>
        </div>

        <div className="pt-2 border-t border-slate-800 space-y-2">
          <label className="text-[11px] font-semibold text-slate-400 block">
            Active Niches Included in Daily Auto-Schedule
          </label>
          <div className="flex flex-wrap gap-1.5">
            {(settings.active_categories || []).map((cat) => {
              const checked = (sched.categories || []).includes(cat);
              return (
                <button
                  key={cat}
                  type="button"
                  onClick={() => {
                    const next = checked
                      ? (sched.categories || []).filter((c) => c !== cat)
                      : [...(sched.categories || []), cat];
                    setSched({ ...sched, categories: next.length ? next : [cat] });
                  }}
                  className={`px-3 py-1 rounded-xl text-[11px] font-semibold border cursor-pointer transition-all ${
                    checked
                      ? 'bg-emerald-500/20 border-emerald-400/60 text-emerald-200'
                      : 'bg-[#0d111a] border-slate-800 text-slate-400 hover:text-slate-200'
                  }`}
                >
                  {checked ? '✓ ' : ''}
                  {cat}
                </button>
              );
            })}
          </div>
        </div>

        <div className="flex flex-col gap-2 pt-2 border-t border-slate-800 text-xs">
          <label className="flex items-center gap-2 cursor-pointer">
            <input
              type="checkbox"
              checked={Boolean(sched.auto_publish)}
              onChange={(e) => setSched({ ...sched, auto_publish: e.target.checked })}
              className="accent-amber-500"
            />
            <span>Auto-publish to YouTube automatically once Director Omar approves</span>
          </label>
          <label className="flex items-center gap-2 cursor-pointer">
            <input
              type="checkbox"
              checked={cleanupRejected}
              onChange={(e) => setCleanupRejected(e.target.checked)}
              className="accent-emerald-500"
            />
            <span>Zed Reject Corner: Auto-delete rejected video/audio files from disk to save storage</span>
          </label>
        </div>

        <button
          type="submit"
          className="px-5 py-2.5 rounded-xl bg-emerald-500 hover:bg-emerald-400 text-slate-950 font-bold text-xs flex items-center gap-1.5 cursor-pointer"
        >
          <Save className="w-4 h-4" />
          Save Automation Settings
        </button>
      </div>
    </form>
  );
};
