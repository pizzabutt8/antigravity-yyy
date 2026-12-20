import React, { useEffect, useState } from 'react';
import { CalendarClock, Cloud, RefreshCw, RotateCcw, Save, XCircle } from 'lucide-react';
import { api } from '../api';
import { ScheduleConfig, StudioSettings } from '../types';

interface ScheduleViewProps {
  settings: StudioSettings;
  onSettingsUpdated: () => void;
}

const JOB_STATUS_COLORS: Record<string, string> = {
  scheduled: 'bg-sky-500/20 text-sky-200 border-sky-500/30',
  queued: 'bg-indigo-500/20 text-indigo-200 border-indigo-500/30',
  processing: 'bg-amber-500/20 text-amber-200 border-amber-500/30',
  uploading: 'bg-violet-500/20 text-violet-200 border-violet-500/30',
  completed: 'bg-emerald-500/20 text-emerald-200 border-emerald-500/30',
  retry_pending: 'bg-orange-500/20 text-orange-200 border-orange-500/30',
  failed: 'bg-rose-500/20 text-rose-200 border-rose-500/30',
  cancelled: 'bg-slate-700/40 text-slate-300 border-slate-600/40',
};

export const ScheduleView: React.FC<ScheduleViewProps> = ({ settings, onSettingsUpdated }) => {
  const [sched, setSched] = useState<ScheduleConfig | null>(null);
  const [captionMode, setCaptionMode] = useState(settings.caption_script_mode);
  const [cleanupRejected, setCleanupRejected] = useState(settings.auto_cleanup_rejected);
  const [msg, setMsg] = useState('');
  const [queueData, setQueueData] = useState<{ backend: string; timezone: string; jobs: any[]; runs: any[] }>({
    backend: 'local_sqlite',
    timezone: 'Asia/Kolkata',
    jobs: [],
    runs: [],
  });
  const [projects, setProjects] = useState<any[]>([]);
  const [selectedProjId, setSelectedProjId] = useState('');
  const [schedDateTime, setSchedDateTime] = useState('');
  const [schedPrivacy, setSchedPrivacy] = useState('public');
  const [schedAutoPub, setSchedAutoPub] = useState(true);
  const [queueBusy, setQueueBusy] = useState(false);

  const loadQueue = async () => {
    try {
      const [q, st] = await Promise.all([api.getCloudJobs(50), api.getState()]);
      setQueueData(q);
      const ready = (st.projects || []).filter((p: any) => p.status === 'gallery' && !p.youtube_video_id);
      setProjects(ready);
      if (!selectedProjId && ready.length > 0) setSelectedProjId(ready[0].id);
    } catch {
      // ignore transient load failure
    }
  };

  useEffect(() => {
    api.getSchedule().then(setSched).catch(() => {});
    loadQueue();
  }, []);

  const handleScheduleProject = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedProjId || !schedDateTime) return;
    setQueueBusy(true);
    try {
      const job = await api.scheduleProjectCloudJob({
        project_id: selectedProjId,
        scheduled_for_local: schedDateTime,
        timezone: sched?.timezone || 'Asia/Kolkata',
        privacy_status: schedPrivacy,
        auto_publish: schedAutoPub,
      });
      setMsg(`Scheduled "${job.title}" for ${new Date(job.scheduled_for).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata' })} IST.`);
      setSchedDateTime('');
      await loadQueue();
    } catch (err: any) {
      setMsg(`Schedule error: ${err.message}`);
    } finally {
      setQueueBusy(false);
    }
  };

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

      {/* Persistent Cloud Scheduler Queue (runs independently via Supabase + GitHub Actions worker) */}
      <div className="rounded-2xl bg-[#151b2b] border border-slate-800 p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-sm font-bold text-white flex items-center gap-2">
              <Cloud className="w-4 h-4 text-sky-400" />
              Cloud Scheduled Uploads Queue (Asia/Kolkata)
            </h3>
            <p className="text-[11px] text-slate-400">
              Jobs persist in Supabase Postgres and are executed by the independent cloud worker even when your laptop is off.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <span className={`px-2.5 py-1 rounded-full text-[10px] font-bold border ${
              queueData.backend === 'supabase_postgres'
                ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-300'
                : 'bg-amber-500/15 border-amber-500/40 text-amber-300'
            }`}>
              {queueData.backend === 'supabase_postgres' ? 'Supabase Cloud Queue' : 'Local SQLite Queue'}
            </span>
            <button
              type="button"
              onClick={() => loadQueue()}
              className="p-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 cursor-pointer"
              title="Refresh queue"
            >
              <RefreshCw className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>

        <div className="grid sm:grid-cols-4 gap-2 pt-2 border-t border-slate-800 items-end">
          <div className="sm:col-span-2">
            <label className="text-[10px] text-slate-400 block mb-1">Gallery Video (Ready to Upload)</label>
            <select
              value={selectedProjId}
              onChange={(e) => setSelectedProjId(e.target.value)}
              className="w-full px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
            >
              {projects.length === 0 && <option value="">No unpublished Gallery videos yet</option>}
              {projects.map((p: any) => (
                <option key={p.id} value={p.id}>{p.title}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="text-[10px] text-slate-400 block mb-1">Date & Time (IST)</label>
            <input
              type="datetime-local"
              value={schedDateTime}
              onChange={(e) => setSchedDateTime(e.target.value)}
              className="w-full px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
            />
          </div>
          <div>
            <label className="text-[10px] text-slate-400 block mb-1">Privacy</label>
            <select
              value={schedPrivacy}
              onChange={(e) => setSchedPrivacy(e.target.value)}
              className="w-full px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
            >
              <option value="public">Public</option>
              <option value="unlisted">Unlisted</option>
              <option value="private">Private</option>
            </select>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <label className="flex items-center gap-2 cursor-pointer text-slate-300">
            <input
              type="checkbox"
              checked={schedAutoPub}
              onChange={(e) => setSchedAutoPub(e.target.checked)}
              className="accent-sky-500"
            />
            <span>Explicitly allow automatic cloud upload for this scheduled task</span>
          </label>
          <button
            type="button"
            disabled={queueBusy || !selectedProjId || !schedDateTime}
            onClick={handleScheduleProject}
            className="px-4 py-2 rounded-xl bg-sky-500 hover:bg-sky-400 disabled:opacity-40 text-slate-950 font-bold text-xs cursor-pointer"
          >
            Schedule Cloud Upload
          </button>
        </div>

        <div className="space-y-2 pt-2 border-t border-slate-800">
          <div className="text-[11px] font-bold text-slate-300">Scheduled & Recent Jobs ({queueData.jobs.length})</div>
          {queueData.jobs.length === 0 ? (
            <div className="text-[11px] text-slate-500">No cloud upload jobs queued yet.</div>
          ) : (
            <div className="space-y-2 max-h-72 overflow-y-auto pr-1">
              {queueData.jobs.map((job: any) => (
                <div key={job.id} className="rounded-xl bg-[#0d111a] border border-slate-800 p-3 flex flex-wrap items-center justify-between gap-2 text-xs">
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className={`px-2 py-0.5 rounded-full text-[10px] font-bold border ${JOB_STATUS_COLORS[job.status] || JOB_STATUS_COLORS.cancelled}`}>
                        {job.status}
                      </span>
                      <span className="font-bold text-white truncate">{job.title || job.job_type}</span>
                      <span className="text-[10px] text-slate-400">
                        {new Date(job.scheduled_for).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata' })} IST · {job.privacy_status}
                      </span>
                    </div>
                    {job.youtube_url && (
                      <a href={job.youtube_url} target="_blank" rel="noreferrer" className="text-[10px] text-emerald-400 hover:underline block mt-1">
                        {job.youtube_url}
                      </a>
                    )}
                    {job.last_error && (
                      <div className="text-[10px] text-rose-300 mt-1 break-all">
                        [{job.error_code || 'error'}] {job.last_error}
                      </div>
                    )}
                    <div className="text-[10px] text-slate-500 mt-0.5">
                      Attempts: {job.attempt_count}/{job.max_attempts} · Type: {job.job_type}
                    </div>
                  </div>
                  <div className="flex items-center gap-1.5">
                    {(job.status === 'failed' || job.status === 'retry_pending' || job.status === 'cancelled') && (
                      <button
                        type="button"
                        onClick={async () => { await api.retryCloudJob(job.id); await loadQueue(); }}
                        className="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-[10px] font-bold text-slate-200 flex items-center gap-1 cursor-pointer"
                      >
                        <RotateCcw className="w-3 h-3" /> Retry
                      </button>
                    )}
                    {['scheduled', 'retry_pending', 'queued'].includes(job.status) && (
                      <button
                        type="button"
                        onClick={async () => { await api.cancelCloudJob(job.id); await loadQueue(); }}
                        className="px-2.5 py-1 rounded-lg bg-rose-500/15 hover:bg-rose-500/30 text-[10px] font-bold text-rose-200 flex items-center gap-1 cursor-pointer"
                      >
                        <XCircle className="w-3 h-3" /> Cancel
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {queueData.runs.length > 0 && (
          <div className="space-y-1.5 pt-2 border-t border-slate-800">
            <div className="text-[11px] font-bold text-slate-300">Recent Worker Execution History</div>
            <div className="space-y-1 max-h-40 overflow-y-auto text-[10px] font-mono">
              {queueData.runs.slice(0, 15).map((run: any) => (
                <div key={run.id} className="text-slate-400">
                  [{new Date(run.started_at).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata' })}] {run.worker_id} · {run.job_id} #{run.attempt_number} → <span className="text-white">{run.status}</span> {run.message ? `(${run.message.slice(0, 90)})` : ''}
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </form>
  );
};
