import React, { useCallback, useEffect, useState } from 'react';
import { CalendarClock, Film, HardDrive, Images, KeyRound, RefreshCw, ShieldCheck } from 'lucide-react';
import { api, getAdminToken, setAdminToken } from './api';
import { CloudImagePackLibrary } from './components/CloudImagePackLibrary';
import { GeminiKeySettings } from './components/GeminiKeySettings';
import { ParkourLibraryView } from './components/ParkourLibraryView';
import { VideoReviewView } from './components/VideoReviewView';

type CloudTab = 'review' | 'schedule' | 'images' | 'parkour' | 'ai';

type Schedule = {
  enabled: boolean;
  daily_time_local: string;
  timezone: string;
  privacy_status: string;
  auto_approve_scripts: boolean;
  auto_publish: boolean;
  next_run_at?: string | null;
  last_run_at?: string | null;
};

type Job = {
  id: string;
  job_type?: string;
  title?: string;
  status: string;
  scheduled_for: string;
  privacy_status?: string;
  youtube_url?: string;
  last_error?: string;
  error_code?: string;
};

export const CloudDashboard: React.FC = () => {
  const [tab, setTab] = useState<CloudTab>('review');
  const [token, setToken] = useState(() => getAdminToken() || localStorage.getItem('lapemint_admin_token') || '');
  const [health, setHealth] = useState<any>(null);
  const [schedule, setSchedule] = useState<Schedule | null>(null);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [runs, setRuns] = useState<any[]>([]);
  const [packs, setPacks] = useState<any[]>([]);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');

  const refresh = useCallback(async () => {
    setError('');
    const [h, s, q, p] = await Promise.all([
      api.getHealth(),
      api.getSchedule(),
      api.getCloudJobs(30),
      api.getCloudImagePacks().catch(() => ({ packs: [] })),
    ]);
    setHealth(h);
    setSchedule(s);
    setJobs(q.jobs || []);
    setRuns(q.runs || []);
    setPacks(p.packs || []);
  }, []);

  useEffect(() => {
    refresh().catch((e) => setError(e.message));
    const timer = window.setInterval(() => refresh().catch(() => {}), 30000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const handleTokenChange = (next: string) => {
    setToken(next);
    setAdminToken(next);
    try {
      if (next.trim()) localStorage.setItem('lapemint_admin_token', next.trim());
      else localStorage.removeItem('lapemint_admin_token');
    } catch {
      // ignore storage errors
    }
  };

  const saveSchedule = async () => {
    if (!schedule) return;
    setBusy(true);
    setError('');
    setMessage('');
    try {
      const saved = await api.saveSchedule({
        enabled: Boolean(schedule.enabled),
        daily_time_local: schedule.daily_time_local,
        timezone: schedule.timezone || 'Asia/Kolkata',
        privacy_status: schedule.privacy_status,
        auto_approve_scripts: Boolean(schedule.auto_approve_scripts),
        auto_publish: false, // Mandatory video review: automatic publishing stays disabled
      });
      setSchedule(saved);
      setMessage('Cloud schedule settings saved. Auto-publish remains OFF (mandatory video review active).');
    } catch (e: any) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  const generateNow = async () => {
    if (
      !window.confirm(
        'Generate 1 new Short immediately? It will be placed in VIDEO REVIEW (never uploaded automatically).'
      )
    ) {
      return;
    }
    setBusy(true);
    setError('');
    setMessage('');
    try {
      const result = await api.generateVideoNow();
      setMessage(
        result.dispatched
          ? `Manual generation started (${result.job?.id || ''}). Watch VIDEO REVIEW → GENERATING / PENDING REVIEW.`
          : `Manual generation job queued (${result.job?.id || ''}).`
      );
      setTab('review');
      await refresh();
    } catch (e: any) {
      setError(e.message || 'Failed to trigger manual generation (unlock with ADMIN_API_TOKEN first).');
    } finally {
      setBusy(false);
    }
  };

  const runNow = async () => {
    if (
      !window.confirm(
        'Start the cloud worker now? It will generate due Shorts into VIDEO REVIEW or upload videos you already approved.'
      )
    ) {
      return;
    }
    setBusy(true);
    setError('');
    setMessage('');
    try {
      const result = await api.runDueCloudJobs();
      setMessage(
        result.dispatched
          ? 'Cloud worker triggered. Check VIDEO REVIEW and Recent Runs for progress.'
          : 'Worker request accepted.'
      );
      await refresh();
    } catch (e: any) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  const jobAction = async (id: string, action: 'retry' | 'cancel') => {
    setBusy(true);
    setError('');
    try {
      if (action === 'retry') await api.retryCloudJob(id);
      else await api.cancelCloudJob(id);
      await refresh();
      setMessage(action === 'retry' ? 'Job queued for retry.' : 'Job cancelled.');
    } catch (e: any) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  const field = 'w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100';
  const card = 'rounded-2xl border border-slate-800 bg-slate-900/80 p-4 sm:p-5';
  const badge = (ok: boolean) =>
    `rounded-full px-2.5 py-1 text-xs font-semibold ${
      ok ? 'bg-emerald-500/15 text-emerald-300' : 'bg-amber-500/15 text-amber-300'
    }`;

  return (
    <div className="min-h-screen bg-[#0b1020] text-slate-100">
      <header className="border-b border-slate-800 bg-slate-950/80">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-4 py-3.5">
          <div>
            <div className="text-xl font-black">
              LAPEMINT <span className="text-sky-400">CLOUD</span>
            </div>
            <div className="text-xs text-slate-400">Remote automation & mandatory video review</div>
          </div>

          <nav className="flex flex-wrap items-center gap-1.5">
            {(
              [
                { id: 'review', label: 'VIDEO REVIEW', icon: <Film className="h-3.5 w-3.5" /> },
                { id: 'schedule', label: 'Schedule & Jobs', icon: <CalendarClock className="h-3.5 w-3.5" /> },
                { id: 'images', label: 'Image Pack Library', icon: <Images className="h-3.5 w-3.5" /> },
                { id: 'parkour', label: 'Parkour Library', icon: <HardDrive className="h-3.5 w-3.5" /> },
                { id: 'ai', label: 'AI / Gemini Key', icon: <KeyRound className="h-3.5 w-3.5" /> },
              ] as const
            ).map((t) => (
              <button
                key={t.id}
                onClick={() => setTab(t.id)}
                className={`flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-bold cursor-pointer transition ${
                  tab === t.id
                    ? 'bg-amber-500 text-slate-950'
                    : 'bg-slate-800/80 text-slate-300 hover:bg-slate-700'
                }`}
              >
                {t.icon}
                {t.label}
              </button>
            ))}
          </nav>

          <div className="flex items-center gap-2">
            <span className="hidden sm:inline-flex items-center gap-1 rounded-full bg-emerald-500/15 border border-emerald-500/30 px-2.5 py-1 text-[11px] font-bold text-emerald-300">
              <ShieldCheck className="h-3.5 w-3.5" /> Approval Mandatory
            </span>
            <span className={badge(Boolean(health?.ok))}>{health?.ok ? 'API ONLINE' : 'CHECKING API'}</span>
            <button
              onClick={() => refresh().catch((e) => setError(e.message))}
              className="rounded-lg bg-slate-800 p-2 text-xs hover:bg-slate-700 cursor-pointer"
              title="Refresh"
            >
              <RefreshCw className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-6xl space-y-5 px-4 py-5">
        {error && (
          <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-3 text-sm text-rose-200">{error}</div>
        )}
        {message && (
          <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-3 text-sm text-emerald-200">
            {message}
          </div>
        )}

        {tab === 'review' && <VideoReviewView />}

        {tab === 'images' && <CloudImagePackLibrary />}

        {tab === 'parkour' && <ParkourLibraryView />}

        {tab === 'ai' && <GeminiKeySettings />}

        {tab === 'schedule' && (
          <>
            <section className={card}>
              <h2 className="mb-3 font-bold">Cloud connection</h2>
              <div className="grid gap-3 text-sm sm:grid-cols-3">
                <div className="rounded-xl bg-slate-950 p-3">
                  <div className="text-xs text-slate-500">Runtime</div>
                  <div className="mt-1 font-semibold">{health?.runtime || '—'}</div>
                </div>
                <div className="rounded-xl bg-slate-950 p-3">
                  <div className="text-xs text-slate-500">Timezone</div>
                  <div className="mt-1 font-semibold">{health?.timezone || 'Asia/Kolkata'}</div>
                </div>
                <div className="rounded-xl bg-slate-950 p-3">
                  <div className="text-xs text-slate-500">Cloud image packs</div>
                  <div className="mt-1 font-semibold">{packs.length}</div>
                </div>
              </div>
              <details className="mt-4">
                <summary className="cursor-pointer text-xs text-slate-400">
                  Admin token (required for Video Review & protected actions)
                </summary>
                <input
                  className={field + ' mt-2'}
                  type="password"
                  value={token}
                  placeholder="Paste ADMIN_API_TOKEN"
                  onChange={(e) => handleTokenChange(e.target.value)}
                />
              </details>
            </section>

            <section className={card}>
              <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="font-bold">Daily automation schedule</h2>
                  <p className="text-xs text-slate-400">
                    Generates Shorts into VIDEO REVIEW automatically — never publishes without your explicit approval.
                  </p>
                </div>
                <div className="flex flex-wrap gap-2">
                  <button
                    disabled={busy}
                    onClick={generateNow}
                    className="rounded-lg bg-amber-500 px-3 py-2 text-xs font-extrabold text-slate-950 hover:bg-amber-400 disabled:opacity-40 cursor-pointer"
                  >
                    Generate Video Now
                  </button>
                  <button
                    disabled={busy}
                    onClick={runNow}
                    className="rounded-lg bg-sky-500 px-3 py-2 text-xs font-bold text-slate-950 hover:bg-sky-400 disabled:opacity-40 cursor-pointer"
                  >
                    Run worker now
                  </button>
                </div>
              </div>
              {schedule ? (
                <div className="space-y-3">
                  <label className="flex items-center gap-2 text-sm cursor-pointer">
                    <input
                      type="checkbox"
                      checked={Boolean(schedule.enabled)}
                      onChange={(e) => setSchedule({ ...schedule, enabled: e.target.checked })}
                      className="accent-emerald-500"
                    />
                    <span>Enable daily scheduled Short generation</span>
                  </label>
                  <div className="grid gap-3 sm:grid-cols-3">
                    <div>
                      <label className="mb-1 block text-xs text-slate-400">Daily time</label>
                      <input
                        className={field}
                        type="time"
                        value={schedule.daily_time_local || '19:50'}
                        onChange={(e) => setSchedule({ ...schedule, daily_time_local: e.target.value })}
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-xs text-slate-400">Timezone</label>
                      <input
                        className={field}
                        value={schedule.timezone || 'Asia/Kolkata'}
                        onChange={(e) => setSchedule({ ...schedule, timezone: e.target.value })}
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-xs text-slate-400">Default privacy (after approval)</label>
                      <select
                        className={field}
                        value={schedule.privacy_status || 'public'}
                        onChange={(e) => setSchedule({ ...schedule, privacy_status: e.target.value })}
                      >
                        <option value="public">Public</option>
                        <option value="unlisted">Unlisted</option>
                        <option value="private">Private</option>
                      </select>
                    </div>
                  </div>
                  <div className="rounded-lg bg-emerald-500/10 border border-emerald-500/30 px-3 py-2 text-xs text-emerald-200 flex items-center gap-2">
                    <ShieldCheck className="h-4 w-4 shrink-0" />
                    <span>Automatic YouTube publishing is locked OFF. Review and approve every video in VIDEO REVIEW.</span>
                  </div>
                  <button
                    disabled={busy}
                    onClick={saveSchedule}
                    className="rounded-lg bg-emerald-500 px-4 py-2 text-xs font-bold text-slate-950 hover:bg-emerald-400 disabled:opacity-40 cursor-pointer"
                  >
                    Save schedule
                  </button>
                </div>
              ) : (
                <p className="text-sm text-slate-500">Loading schedule...</p>
              )}
            </section>

            <section className={card}>
              <h2 className="mb-3 font-bold">Cloud jobs ({jobs.length})</h2>
              {jobs.length ? (
                <div className="space-y-2">
                  {jobs.map((job) => (
                    <div key={job.id} className="rounded-xl border border-slate-800 bg-slate-950 p-3">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div>
                          <span className="mr-2 rounded-full bg-slate-800 px-2 py-1 text-[10px] uppercase">
                            {job.status}
                          </span>
                          <span className="text-sm font-semibold">{job.title || job.job_type || job.id}</span>
                          <div className="mt-1 text-xs text-slate-500">
                            {job.scheduled_for
                              ? new Date(job.scheduled_for).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata' }) + ' IST'
                              : 'No scheduled time'}{' '}
                            · {job.privacy_status || 'privacy not set'}
                          </div>
                        </div>
                        <div className="flex gap-2">
                          {['failed', 'retry_pending', 'cancelled'].includes(job.status) && (
                            <button
                              disabled={busy}
                              onClick={() => jobAction(job.id, 'retry')}
                              className="rounded-lg bg-slate-800 px-3 py-1.5 text-xs cursor-pointer"
                            >
                              Retry
                            </button>
                          )}
                          {['scheduled', 'retry_pending', 'queued'].includes(job.status) && (
                            <button
                              disabled={busy}
                              onClick={() => jobAction(job.id, 'cancel')}
                              className="rounded-lg bg-rose-950 px-3 py-1.5 text-xs text-rose-200 cursor-pointer"
                            >
                              Cancel
                            </button>
                          )}
                        </div>
                      </div>
                      {job.youtube_url && (
                        <a
                          className="mt-2 block text-xs text-emerald-300 underline"
                          href={job.youtube_url}
                          target="_blank"
                          rel="noreferrer"
                        >
                          Open YouTube video
                        </a>
                      )}
                      {job.last_error && (
                        <p className="mt-2 break-words text-xs text-rose-300">
                          {job.error_code || 'Error'}: {job.last_error}
                        </p>
                      )}
                    </div>
                  ))}
                </div>
              ) : (
                <p className="text-sm text-slate-500">No cloud jobs found yet.</p>
              )}
            </section>

            <section className={card}>
              <h2 className="mb-3 font-bold">Recent worker runs</h2>
              {runs.length ? (
                <div className="space-y-2">
                  {runs.slice(0, 15).map((run: any) => (
                    <div key={run.id} className="rounded-lg bg-slate-950 p-3 text-xs">
                      <div className="flex flex-wrap justify-between gap-2">
                        <span className="font-semibold">
                          {run.status} · {run.worker_id || 'worker'}
                        </span>
                        <span className="text-slate-500">
                          {run.started_at
                            ? new Date(run.started_at).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata' }) + ' IST'
                            : ''}
                        </span>
                      </div>
                      <div className="mt-1 break-words text-slate-400">{run.message || run.job_id || ''}</div>
                    </div>
                  ))}
                </div>
              ) : (
                <p className="text-sm text-slate-500">No worker runs recorded yet.</p>
              )}
            </section>
          </>
        )}
      </main>
    </div>
  );
};

export default CloudDashboard;
