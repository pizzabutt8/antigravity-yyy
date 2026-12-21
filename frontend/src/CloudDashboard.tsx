import React, { useCallback, useEffect, useState } from 'react';

const API = (import.meta as any).env?.VITE_API_BASE_URL || 'https://lapemint-cloud-api.sanskarp807.workers.dev';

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

export default function CloudDashboard() {
  const [token, setToken] = useState(() => localStorage.getItem('lapemint_admin_token') || '');
  const [health, setHealth] = useState<any>(null);
  const [schedule, setSchedule] = useState<Schedule | null>(null);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [runs, setRuns] = useState<any[]>([]);
  const [packs, setPacks] = useState<any[]>([]);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');

  const headers = useCallback(() => ({
    'Content-Type': 'application/json',
    ...(token.trim() ? { Authorization: `Bearer ${token.trim()}` } : {}),
  }), [token]);

  const request = useCallback(async (path: string, init: RequestInit = {}) => {
    const response = await fetch(`${API.replace(/\/+$/, '')}${path}`, {
      ...init,
      headers: { ...headers(), ...(init.headers || {}) },
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.error || body.message || `HTTP ${response.status}`);
    return body;
  }, [headers]);

  const refresh = useCallback(async () => {
    setError('');
    const [h, s, q, p] = await Promise.all([
      request('/api/health'),
      request('/api/schedule'),
      request('/api/cloud-jobs?limit=30'),
      request('/api/cloud-image-packs?include_legacy=0'),
    ]);
    setHealth(h);
    setSchedule(s);
    setJobs(q.jobs || []);
    setRuns(q.runs || []);
    setPacks(p.packs || []);
  }, [request]);

  useEffect(() => {
    refresh().catch((e) => setError(e.message));
    const timer = window.setInterval(() => refresh().catch((e) => setError(e.message)), 60000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const saveSchedule = async () => {
    if (!schedule) return;
    setBusy(true);
    setError('');
    setMessage('');
    try {
      const saved = await request('/api/schedule', {
        method: 'POST',
        body: JSON.stringify({
          enabled: Boolean(schedule.enabled),
          daily_time_local: schedule.daily_time_local,
          timezone: schedule.timezone || 'Asia/Kolkata',
          privacy_status: schedule.privacy_status,
          auto_approve_scripts: Boolean(schedule.auto_approve_scripts),
          auto_publish: Boolean(schedule.auto_publish),
        }),
      });
      setSchedule(saved);
      setMessage('Cloud schedule settings saved.');
    } catch (e: any) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  const runNow = async () => {
    if (!window.confirm('Start the cloud worker now? It may process due jobs and publish jobs configured for automatic upload.')) return;
    setBusy(true);
    setError('');
    setMessage('');
    try {
      const result = await request('/api/cloud-jobs/run-due', {
        method: 'POST',
        body: JSON.stringify({ dry_run: false }),
      });
      setMessage(result.dispatched ? 'Cloud worker triggered. Check Recent Runs for progress.' : 'Worker request accepted.');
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
      await request(`/api/cloud-jobs/${encodeURIComponent(id)}/${action}`, { method: 'POST' });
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
  const badge = (ok: boolean) => `rounded-full px-2.5 py-1 text-xs font-semibold ${ok ? 'bg-emerald-500/15 text-emerald-300' : 'bg-amber-500/15 text-amber-300'}`;

  return (
    <div className="min-h-screen bg-[#0b1020] text-slate-100">
      <header className="border-b border-slate-800 bg-slate-950/80">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-4 py-4">
          <div>
            <div className="text-xl font-black">LAPEMINT <span className="text-sky-400">CLOUD</span></div>
            <div className="text-xs text-slate-400">Remote automation control panel</div>
          </div>
          <div className="flex items-center gap-2">
            <span className={badge(Boolean(health?.ok))}>{health?.ok ? 'API ONLINE' : 'CHECKING API'}</span>
            <button onClick={() => refresh().catch(e => setError(e.message))} className="rounded-lg bg-slate-800 px-3 py-2 text-xs">Refresh</button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-6xl space-y-5 px-4 py-5">
        {error && <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-3 text-sm text-rose-200">{error}</div>}
        {message && <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-3 text-sm text-emerald-200">{message}</div>}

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
              <div className="text-xs text-slate-500">Image packs</div>
              <div className="mt-1 font-semibold">{packs.length}</div>
            </div>
          </div>
          <details className="mt-4">
            <summary className="cursor-pointer text-xs text-slate-400">Admin token (only if API admin protection is enabled)</summary>
            <input className={field + ' mt-2'} type="password" value={token} placeholder="Paste ADMIN_API_TOKEN" onChange={e => {
              setToken(e.target.value);
              localStorage.setItem('lapemint_admin_token', e.target.value);
            }} />
          </details>
        </section>

        <section className={card}>
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="font-bold">Daily automation</h2>
              <p className="mt-1 text-xs text-slate-400">Settings are stored in Supabase, independent of your laptop.</p>
            </div>
            <button disabled={busy} onClick={runNow} className="rounded-xl bg-sky-400 px-4 py-2.5 text-sm font-bold text-slate-950 disabled:opacity-50">Run cloud worker now</button>
          </div>

          {schedule ? (
            <div className="space-y-4">
              <label className="flex items-center justify-between rounded-xl bg-slate-950 p-3">
                <span className="text-sm font-semibold">Enable daily automation</span>
                <input type="checkbox" className="h-5 w-5 accent-sky-400" checked={Boolean(schedule.enabled)} onChange={e => setSchedule({...schedule, enabled:e.target.checked})} />
              </label>
              <div className="grid gap-3 sm:grid-cols-3">
                <label className="text-xs text-slate-400">Daily time (IST)
                  <input className={field + ' mt-1'} type="time" value={schedule.daily_time_local || '11:30'} onChange={e => setSchedule({...schedule,daily_time_local:e.target.value})} />
                </label>
                <label className="text-xs text-slate-400">Timezone
                  <input className={field + ' mt-1'} value={schedule.timezone || 'Asia/Kolkata'} onChange={e => setSchedule({...schedule,timezone:e.target.value})} />
                </label>
                <label className="text-xs text-slate-400">YouTube privacy
                  <select className={field + ' mt-1'} value={schedule.privacy_status || 'private'} onChange={e => setSchedule({...schedule,privacy_status:e.target.value})}>
                    <option value="private">Private</option>
                    <option value="unlisted">Unlisted</option>
                    <option value="public">Public</option>
                  </select>
                </label>
              </div>
              <div className="space-y-2 rounded-xl bg-slate-950 p-3">
                <label className="flex items-center gap-2 text-sm">
                  <input type="checkbox" className="accent-sky-400" checked={Boolean(schedule.auto_approve_scripts)} onChange={e => setSchedule({...schedule,auto_approve_scripts:e.target.checked})} />
                  Auto-approve scripts
                </label>
                <label className="flex items-center gap-2 text-sm">
                  <input type="checkbox" className="accent-rose-400" checked={Boolean(schedule.auto_publish)} onChange={e => setSchedule({...schedule,auto_publish:e.target.checked})} />
                  Allow automatic YouTube publishing
                </label>
                <p className="text-xs text-amber-300">Keep automatic publishing off if you want to approve each video yourself.</p>
              </div>
              <button disabled={busy} onClick={saveSchedule} className="rounded-xl bg-emerald-400 px-5 py-2.5 text-sm font-bold text-slate-950 disabled:opacity-50">Save schedule settings</button>
              <div className="text-xs text-slate-500">Last run: {schedule.last_run_at || 'Not recorded'} · Next run: {schedule.next_run_at || 'Not calculated by API'}</div>
            </div>
          ) : <div className="text-sm text-slate-500">Loading schedule configuration…</div>}
        </section>

        <section className={card}>
          <div className="mb-3 flex items-center justify-between">
            <div><h2 className="font-bold">Cloud job queue</h2><p className="text-xs text-slate-400">Persistent jobs and upload status</p></div>
            <span className="text-xs text-slate-500">{jobs.length} jobs</span>
          </div>
          {jobs.length ? <div className="space-y-2">{jobs.map(job => (
            <div key={job.id} className="rounded-xl border border-slate-800 bg-slate-950 p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <span className="mr-2 rounded-full bg-slate-800 px-2 py-1 text-[10px] uppercase">{job.status}</span>
                  <span className="text-sm font-semibold">{job.title || job.job_type || job.id}</span>
                  <div className="mt-1 text-xs text-slate-500">{job.scheduled_for ? new Date(job.scheduled_for).toLocaleString('en-IN',{timeZone:'Asia/Kolkata'})+' IST' : 'No scheduled time'} · {job.privacy_status || 'privacy not set'}</div>
                </div>
                <div className="flex gap-2">
                  {['failed','retry_pending','cancelled'].includes(job.status) && <button disabled={busy} onClick={() => jobAction(job.id,'retry')} className="rounded-lg bg-slate-800 px-3 py-1.5 text-xs">Retry</button>}
                  {['scheduled','retry_pending','queued'].includes(job.status) && <button disabled={busy} onClick={() => jobAction(job.id,'cancel')} className="rounded-lg bg-rose-950 px-3 py-1.5 text-xs text-rose-200">Cancel</button>}
                </div>
              </div>
              {job.youtube_url && <a className="mt-2 block text-xs text-emerald-300 underline" href={job.youtube_url} target="_blank" rel="noreferrer">Open YouTube video</a>}
              {job.last_error && <p className="mt-2 break-words text-xs text-rose-300">{job.error_code || 'Error'}: {job.last_error}</p>}
            </div>
          ))}</div> : <p className="text-sm text-slate-500">No cloud jobs found yet.</p>}
        </section>

        <section className={card}>
          <h2 className="mb-3 font-bold">Recent worker runs</h2>
          {runs.length ? <div className="space-y-2">{runs.slice(0,15).map((run:any) => (
            <div key={run.id} className="rounded-lg bg-slate-950 p-3 text-xs">
              <div className="flex flex-wrap justify-between gap-2">
                <span className="font-semibold">{run.status} · {run.worker_id || 'worker'}</span>
                <span className="text-slate-500">{run.started_at ? new Date(run.started_at).toLocaleString('en-IN',{timeZone:'Asia/Kolkata'})+' IST' : ''}</span>
              </div>
              <div className="mt-1 break-words text-slate-400">{run.message || run.job_id || ''}</div>
            </div>
          ))}</div> : <p className="text-sm text-slate-500">No worker runs recorded yet.</p>}
        </section>

        <p className="pb-4 text-center text-xs text-slate-600">Phase 1 dashboard. Video editing and full Studio controls are not migrated yet.</p>
      </main>
    </div>
  );
}
