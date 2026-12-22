import React, { useEffect, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  ExternalLink,
  Film,
  Loader2,
  Lock,
  LogOut,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  ThumbsDown,
  ThumbsUp,
  Trash2,
  Upload,
} from 'lucide-react';
import { api, getAdminToken, setAdminToken } from '../api';

type SectionKey = 'pending_review' | 'generating' | 'approved_uploading' | 'published' | 'rejected';

const SECTION_META: Array<{ key: SectionKey; label: string; color: string }> = [
  { key: 'pending_review', label: 'PENDING REVIEW', color: 'text-amber-300 border-amber-500/40 bg-amber-500/15' },
  { key: 'generating', label: 'GENERATING', color: 'text-sky-300 border-sky-500/40 bg-sky-500/15' },
  { key: 'approved_uploading', label: 'APPROVED / UPLOADING', color: 'text-violet-300 border-violet-500/40 bg-violet-500/15' },
  { key: 'published', label: 'PUBLISHED', color: 'text-emerald-300 border-emerald-500/40 bg-emerald-500/15' },
  { key: 'rejected', label: 'REJECTED', color: 'text-rose-300 border-rose-500/40 bg-rose-500/15' },
];

const STATUS_BADGE: Record<string, string> = {
  scheduled: 'bg-sky-500/20 text-sky-200 border-sky-500/30',
  queued: 'bg-indigo-500/20 text-indigo-200 border-indigo-500/30',
  processing: 'bg-amber-500/20 text-amber-200 border-amber-500/30',
  pending_review: 'bg-amber-500/25 text-amber-200 border-amber-400/50',
  approved: 'bg-violet-500/20 text-violet-200 border-violet-400/40',
  uploading: 'bg-fuchsia-500/20 text-fuchsia-200 border-fuchsia-400/40',
  completed: 'bg-emerald-500/20 text-emerald-200 border-emerald-400/40',
  rejected: 'bg-rose-500/20 text-rose-200 border-rose-400/40',
  review_limit_reached: 'bg-red-600/25 text-red-200 border-red-400/60',
  retry_pending: 'bg-orange-500/20 text-orange-200 border-orange-400/40',
  failed: 'bg-rose-500/20 text-rose-200 border-rose-400/40',
};

function fmtIst(iso?: string | null) {
  if (!iso) return '—';
  try {
    return `${new Date(iso).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata' })} IST`;
  } catch {
    return iso;
  }
}

function fmtDur(sec?: number) {
  if (!sec || sec <= 0) return '—';
  const s = Math.round(sec);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

interface ReviewCardProps {
  job: any;
  defaultPrivacy: string;
  busyId: string;
  onApprove: (jobId: string, payload: { title: string; description: string; tags: string[]; privacy_status: string }) => void;
  onReject: (jobId: string, reason: string) => void;
  onDelete: (jobId: string) => void;
}

const PendingReviewCard: React.FC<ReviewCardProps> = ({ job, defaultPrivacy, busyId, onApprove, onReject, onDelete }) => {
  const [title, setTitle] = useState(job.title || '');
  const [description, setDescription] = useState(job.description || '');
  const [tagsText, setTagsText] = useState((job.tags || []).join(', '));
  const [privacy, setPrivacy] = useState(job.privacy_status || defaultPrivacy || 'public');
  const [rejectOpen, setRejectOpen] = useState(false);
  const [rejectReason, setRejectReason] = useState('');

  useEffect(() => {
    setTitle(job.title || '');
    setDescription(job.description || '');
    setTagsText((job.tags || []).join(', '));
    setPrivacy(job.privacy_status || defaultPrivacy || 'public');
  }, [job.id]);

  const busy = busyId === job.id;
  const parsedTags = tagsText
    .split(',')
    .map((t: string) => t.trim().replace(/^#/, ''))
    .filter(Boolean)
    .slice(0, 20);

  return (
    <div className="rounded-2xl bg-[#111827] border border-amber-500/35 p-4 grid grid-cols-1 lg:grid-cols-12 gap-4">
      <div className="lg:col-span-4 flex flex-col items-center">
        <div className="w-full max-w-[270px] aspect-[9/16] rounded-xl overflow-hidden bg-black border border-slate-700 shadow-lg">
          <video
            key={job.id}
            src={api.reviewVideoUrl(job.id)}
            controls
            playsInline
            preload="metadata"
            className="w-full h-full object-contain"
          />
        </div>
        <div className="mt-2 flex flex-wrap justify-center gap-2 text-[11px] text-slate-400">
          <span className="flex items-center gap-1">
            <Clock className="w-3 h-3" /> {fmtDur(job.duration_sec)}
          </span>
          <span>·</span>
          <span>
            {job.replacement_count > 0 ? `Replacement #${job.replacement_count}/${job.max_replacements}` : 'Original'}
          </span>
        </div>
        {(job.background_filename || job.gameplay_title || job.background_drive_file_id || job.gameplay_drive_file_id) && (
          <div
            className="mt-1.5 text-[10px] text-emerald-300/95 text-center max-w-[270px] space-y-0.5"
            title={job.background_drive_file_id || job.gameplay_drive_file_id || job.gameplay_id}
          >
            <div className="truncate font-semibold">
              BG [{(job.background_source || 'google_drive').toUpperCase()}]: {job.background_filename || job.gameplay_title}
            </div>
            {(job.background_drive_file_id || job.gameplay_drive_file_id) && (
              <div className="font-mono text-[9px] text-slate-400 truncate">
                Drive ID: {job.background_drive_file_id || job.gameplay_drive_file_id}
                {job.background_file_size > 0
                  ? ` · ${(job.background_file_size / 1024 / 1024).toFixed(1)} MB`
                  : ''}
                {job.background_download_verified && job.background_render_verified ? ' · ✓ Verified' : ''}
              </div>
            )}
          </div>
        )}
      </div>

      <div className="lg:col-span-8 flex flex-col gap-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 flex-wrap">
            <span className={`px-2.5 py-0.5 rounded-full text-[10px] font-bold border ${STATUS_BADGE.pending_review}`}>
              PENDING REVIEW
            </span>
            <span className="text-[11px] text-slate-400">Generated: {fmtIst(job.generated_at || job.updated_at)}</span>
          </div>
          <span className="text-[10px] font-mono text-slate-500">{job.id}</span>
        </div>

        <div>
          <label className="text-[11px] font-semibold text-slate-300 block mb-1">
            Title ({title.length}/95)
          </label>
          <input
            value={title}
            maxLength={95}
            onChange={(e) => setTitle(e.target.value)}
            className="w-full px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-sm text-white focus:border-amber-400 outline-none"
          />
        </div>

        <div>
          <label className="text-[11px] font-semibold text-slate-300 block mb-1">Description</label>
          <textarea
            value={description}
            rows={3}
            onChange={(e) => setDescription(e.target.value)}
            className="w-full px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white focus:border-amber-400 outline-none"
          />
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
          <div className="sm:col-span-2">
            <label className="text-[11px] font-semibold text-slate-300 block mb-1">Tags (comma-separated)</label>
            <input
              value={tagsText}
              onChange={(e) => setTagsText(e.target.value)}
              placeholder="shorts, minecraft, hindi"
              className="w-full px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
            />
          </div>
          <div>
            <label className="text-[11px] font-semibold text-slate-300 block mb-1">YouTube Privacy</label>
            <select
              value={privacy}
              onChange={(e) => setPrivacy(e.target.value)}
              className="w-full px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
            >
              <option value="public">Public</option>
              <option value="unlisted">Unlisted</option>
              <option value="private">Private</option>
            </select>
          </div>
        </div>

        {rejectOpen && (
          <div className="rounded-xl bg-rose-500/10 border border-rose-500/40 p-3 space-y-2">
            <label className="text-[11px] font-bold text-rose-200 block">
              Optional rejection reason (guides the replacement video):
            </label>
            <input
              value={rejectReason}
              onChange={(e) => setRejectReason(e.target.value)}
              placeholder="e.g. Boring hook, wrong images, audio too fast..."
              className="w-full px-3 py-1.5 rounded-lg bg-[#0d111a] border border-rose-500/40 text-xs text-white"
            />
            <div className="flex gap-2">
              <button
                type="button"
                disabled={busy}
                onClick={() => {
                  if (window.confirm('Reject this video and automatically generate a replacement?')) {
                    onReject(job.id, rejectReason);
                    setRejectOpen(false);
                  }
                }}
                className="px-3 py-1.5 rounded-lg bg-rose-500 hover:bg-rose-400 disabled:opacity-40 text-white font-bold text-xs cursor-pointer"
              >
                Confirm Reject & Regenerate
              </button>
              <button
                type="button"
                onClick={() => setRejectOpen(false)}
                className="px-3 py-1.5 rounded-lg bg-slate-800 text-slate-200 text-xs cursor-pointer"
              >
                Cancel
              </button>
            </div>
          </div>
        )}

        <div className="flex flex-wrap gap-2 pt-2 border-t border-slate-800 mt-auto">
          <button
            type="button"
            disabled={busy || !title.trim()}
            onClick={() => {
              if (
                window.confirm(
                  `Approve and upload "${title.trim()}" to YouTube as ${privacy.toUpperCase()}?`
                )
              ) {
                onApprove(job.id, {
                  title: title.trim(),
                  description: description.trim(),
                  tags: parsedTags,
                  privacy_status: privacy,
                });
              }
            }}
            className="px-5 py-2.5 rounded-xl bg-emerald-500 hover:bg-emerald-400 disabled:opacity-40 text-slate-950 font-extrabold text-xs flex items-center gap-1.5 cursor-pointer"
          >
            {busy ? <Loader2 className="w-4 h-4 animate-spin" /> : <ThumbsUp className="w-4 h-4" />}
            APPROVE & UPLOAD
          </button>

          <button
            type="button"
            disabled={busy}
            onClick={() => setRejectOpen((v) => !v)}
            className="px-5 py-2.5 rounded-xl bg-rose-500/20 hover:bg-rose-500/30 border border-rose-500/40 disabled:opacity-40 text-rose-200 font-extrabold text-xs flex items-center gap-1.5 cursor-pointer"
          >
            <ThumbsDown className="w-4 h-4" />
            REJECT & REGENERATE
          </button>

          <button
            type="button"
            disabled={busy}
            onClick={() => {
              if (
                window.confirm(
                  `Permanently reject and DELETE "${title.trim() || job.id}"? It will be removed from storage and NO replacement will be generated.`
                )
              ) {
                onDelete(job.id);
              }
            }}
            className="px-5 py-2.5 rounded-xl bg-red-600/25 hover:bg-red-600/40 border border-red-500/50 disabled:opacity-40 text-red-200 font-extrabold text-xs flex items-center gap-1.5 cursor-pointer"
          >
            {busy ? <Loader2 className="w-4 h-4 animate-spin" /> : <Trash2 className="w-4 h-4" />}
            REJECT & DELETE
          </button>
        </div>
      </div>
    </div>
  );
};

export const VideoReviewView: React.FC = () => {
  const [tokenInput, setTokenInput] = useState(getAdminToken());
  const [unlocked, setUnlocked] = useState(Boolean(getAdminToken()));
  const [authNotConfigured, setAuthNotConfigured] = useState(false);

  const [section, setSection] = useState<SectionKey>('pending_review');
  const [data, setData] = useState<any>(null);
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState('');
  const [generating, setGenerating] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const loadQueue = async (silent = false) => {
    if (!getAdminToken()) {
      setUnlocked(false);
      return;
    }
    if (!silent) setLoading(true);
    try {
      const res = await api.getReviewQueue();
      setData(res);
      setAuthNotConfigured(false);
      setUnlocked(true);
      setError('');
    } catch (err: any) {
      if (err?.status === 503) {
        setAuthNotConfigured(true);
        setError(err.message);
      } else if (err?.status === 401) {
        setAdminToken('');
        setUnlocked(false);
        setError('Invalid Admin API token. Please sign in again.');
      } else {
        setError(err.message || 'Failed to load review queue.');
      }
    } finally {
      if (!silent) setLoading(false);
    }
  };

  useEffect(() => {
    if (!unlocked) return;
    loadQueue();
    const timer = window.setInterval(() => loadQueue(true), 12000);
    return () => window.clearInterval(timer);
  }, [unlocked]);

  const handleUnlock = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!tokenInput.trim()) return;
    setAdminToken(tokenInput.trim());
    setError('');
    await loadQueue();
  };

  const handleApprove = async (
    jobId: string,
    payload: { title: string; description: string; tags: string[]; privacy_status: string }
  ) => {
    setBusyId(jobId);
    setError('');
    setNotice('');
    try {
      const res = await api.approveReviewJob(jobId, payload);
      setNotice(
        res.dispatched
          ? `Approved! Upload job ${res.upload_job?.id || ''} created & GitHub Actions worker dispatched.`
          : `Approved! Upload job ${res.upload_job?.id || ''} queued (next cron will upload it).`
      );
      setSection('approved_uploading');
      await loadQueue(true);
    } catch (err: any) {
      setError(err.message || 'Approval failed.');
    } finally {
      setBusyId('');
    }
  };

  const handleReject = async (jobId: string, reason: string) => {
    setBusyId(jobId);
    setError('');
    setNotice('');
    try {
      const res = await api.rejectReviewJob(jobId, reason);
      if (res.limit_reached) {
        setNotice(
          `Rejected (${res.replacement_count}/${res.max_replacements}). Replacement limit reached — generation paused so API credits are protected.`
        );
        setSection('rejected');
      } else {
        setNotice(
          `Rejected! Replacement #${res.replacement_count}/${res.max_replacements} queued automatically (${res.replacement_job?.id || ''}).`
        );
        setSection('generating');
      }
      await loadQueue(true);
    } catch (err: any) {
      setError(err.message || 'Rejection failed.');
    } finally {
      setBusyId('');
    }
  };

  const handleDelete = async (jobId: string) => {
    setBusyId(jobId);
    setError('');
    setNotice('');
    try {
      const res = await api.deleteReviewJob(jobId);
      const removedFiles = res.deleted_storage_keys?.length || 0;
      setNotice(
        `Video rejected & deleted (${jobId})${removedFiles ? ` · ${removedFiles} storage file(s) cleaned up` : ''}. No replacement queued.`
      );
      await loadQueue(true);
    } catch (err: any) {
      setError(err.message || 'Delete failed.');
    } finally {
      setBusyId('');
    }
  };

  const handleGenerateNow = async () => {
    if (
      !window.confirm(
        'Generate 1 new Short right now? It will be saved to Supabase Storage and appear in PENDING REVIEW (never auto-uploaded).'
      )
    ) {
      return;
    }
    setGenerating(true);
    setError('');
    setNotice('');
    try {
      const res = await api.generateVideoNow();
      setNotice(
        res.dispatched
          ? `Generation started! Job ${res.job?.id || ''} created & GitHub Actions dispatched. The finished video will appear in PENDING REVIEW.`
          : `Job ${res.job?.id || ''} created in queue${res.dispatch_error ? ` (dispatch note: ${res.dispatch_error})` : ''}.`
      );
      setSection('generating');
      await loadQueue(true);
    } catch (err: any) {
      setError(err.message || 'Failed to start manual video generation.');
    } finally {
      setGenerating(false);
    }
  };

  if (!unlocked) {
    return (
      <div className="p-6 max-w-md mx-auto">
        <form
          onSubmit={handleUnlock}
          className="rounded-2xl bg-[#151b2b] border border-slate-700 p-6 space-y-4 shadow-xl"
        >
          <div className="flex items-center gap-2 text-amber-300">
            <Lock className="w-5 h-5" />
            <h2 className="text-lg font-extrabold text-white">VIDEO REVIEW — Admin Unlock</h2>
          </div>
          <p className="text-xs text-slate-400">
            Enter your Cloudflare Worker <code className="text-cyan-300">ADMIN_API_TOKEN</code> to watch pending Shorts,
            approve uploads, or request replacements. Mandatory approval is always enforced.
          </p>
          {authNotConfigured && (
            <div className="p-3 rounded-xl bg-amber-500/15 border border-amber-500/40 text-xs text-amber-200">
              <code>ADMIN_API_TOKEN</code> is not yet set on the Cloudflare Worker. Run{' '}
              <code>npx wrangler secret put ADMIN_API_TOKEN</code> in <code>cloudflare-worker/</code>.
            </div>
          )}
          {error && (
            <div className="p-2.5 rounded-xl bg-rose-500/15 border border-rose-500/40 text-xs text-rose-200">
              {error}
            </div>
          )}
          <input
            type="password"
            value={tokenInput}
            onChange={(e) => setTokenInput(e.target.value)}
            placeholder="Paste ADMIN_API_TOKEN..."
            className="w-full px-3 py-2.5 rounded-xl bg-[#0d111a] border border-slate-700 text-sm text-white"
          />
          <button
            type="submit"
            disabled={!tokenInput.trim()}
            className="w-full py-2.5 rounded-xl bg-amber-500 hover:bg-amber-400 disabled:opacity-40 text-slate-950 font-extrabold text-xs cursor-pointer"
          >
            Unlock Video Review
          </button>
        </form>
      </div>
    );
  }

  const counts = data?.counts || {
    generating: 0,
    pending_review: 0,
    approved_uploading: 0,
    published: 0,
    rejected: 0,
  };
  const items: any[] = data?.sections?.[section] || [];
  const defaultPrivacy = data?.schedule?.privacy_status || 'public';

  return (
    <div className="p-4 sm:p-5 max-w-7xl mx-auto space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-extrabold text-white flex items-center gap-2">
            <Film className="w-5 h-5 text-amber-400" />
            VIDEO REVIEW & APPROVAL
          </h2>
          <p className="text-xs text-slate-400 flex items-center gap-1.5 mt-0.5">
            <ShieldCheck className="w-3.5 h-3.5 text-emerald-400" />
            Mandatory approval active — no video can upload to YouTube until you click APPROVE & UPLOAD.
            Auto-refreshes every 12s.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            onClick={handleGenerateNow}
            disabled={generating}
            className="px-4 py-1.5 rounded-xl bg-amber-500 hover:bg-amber-400 disabled:opacity-40 text-xs font-extrabold text-slate-950 flex items-center gap-1.5 cursor-pointer shadow"
          >
            {generating ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Sparkles className="w-3.5 h-3.5" />}
            {generating ? 'Starting...' : 'Generate Video Now'}
          </button>
          <button
            onClick={() => loadQueue()}
            disabled={loading}
            className="px-3 py-1.5 rounded-xl bg-slate-800 hover:bg-slate-700 text-xs text-slate-200 flex items-center gap-1.5 cursor-pointer"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </button>
          <button
            onClick={() => {
              setAdminToken('');
              setTokenInput('');
              setUnlocked(false);
              setData(null);
            }}
            className="px-3 py-1.5 rounded-xl bg-slate-800 hover:bg-slate-700 text-xs text-slate-300 flex items-center gap-1.5 cursor-pointer"
          >
            <LogOut className="w-3.5 h-3.5" />
            Lock
          </button>
        </div>
      </div>

      {error && (
        <div className="p-3 rounded-xl bg-rose-500/15 border border-rose-500/40 text-xs text-rose-200 flex items-center gap-2">
          <AlertTriangle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}
      {notice && (
        <div className="p-3 rounded-xl bg-emerald-500/15 border border-emerald-500/40 text-xs text-emerald-200 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{notice}</span>
        </div>
      )}

      {/* Section Tabs */}
      <div className="flex flex-wrap gap-2">
        {SECTION_META.map((tab) => {
          const active = section === tab.key;
          return (
            <button
              key={tab.key}
              onClick={() => setSection(tab.key)}
              className={`px-3.5 py-2 rounded-xl text-xs font-bold border transition flex items-center gap-2 cursor-pointer ${
                active ? tab.color : 'bg-[#151b2b] border-slate-800 text-slate-400 hover:text-slate-200'
              }`}
            >
              <span>{tab.label}</span>
              <span className="px-1.5 py-0.2 rounded-full bg-black/30 text-[10px]">
                {counts[tab.key]}
              </span>
            </button>
          );
        })}
      </div>

      {/* Content */}
      {loading && !data ? (
        <div className="py-12 text-center text-xs text-slate-400 flex items-center justify-center gap-2">
          <Loader2 className="w-4 h-4 animate-spin" /> Loading review queue...
        </div>
      ) : items.length === 0 ? (
        <div className="rounded-2xl bg-[#151b2b] border border-slate-800 p-8 text-center text-xs text-slate-400">
          No videos in <strong>{section.replace('_', ' ').toUpperCase()}</strong> right now.
        </div>
      ) : section === 'pending_review' ? (
        <div className="space-y-4">
          {items.map((job) => (
            <PendingReviewCard
              key={job.id}
              job={job}
              defaultPrivacy={defaultPrivacy}
              busyId={busyId}
              onApprove={handleApprove}
              onReject={handleReject}
              onDelete={handleDelete}
            />
          ))}
        </div>
      ) : (
        <div className="space-y-3">
          {items.map((job) => (
            <div
              key={job.id}
              className={`rounded-2xl bg-[#151b2b] border p-4 flex flex-wrap items-center justify-between gap-3 ${
                job.status === 'review_limit_reached' ? 'border-red-500/60' : 'border-slate-800'
              }`}
            >
              <div className="min-w-0 flex-1 space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span
                    className={`px-2 py-0.5 rounded-full text-[10px] font-bold border ${
                      STATUS_BADGE[job.status] || 'bg-slate-700 text-slate-200 border-slate-600'
                    }`}
                  >
                    {job.status.replace(/_/g, ' ').toUpperCase()}
                  </span>
                  <span className="text-sm font-bold text-white truncate">
                    {job.title || job.category || job.job_type}
                  </span>
                  {job.replacement_count > 0 && (
                    <span className="text-[10px] text-amber-300">
                      Replacement #{job.replacement_count}/{job.max_replacements}
                    </span>
                  )}
                </div>

                <div className="text-[11px] text-slate-400">
                  {section === 'published'
                    ? `Uploaded: ${fmtIst(job.uploaded_at || job.completed_at)}`
                    : `Updated: ${fmtIst(job.updated_at)} · Privacy: ${job.privacy_status}`}
                  {job.attempt_count > 0 && ` · Attempts: ${job.attempt_count}/${job.max_attempts}`}
                </div>

                {job.status === 'review_limit_reached' && (
                  <div className="text-xs text-red-200 bg-red-500/15 border border-red-500/40 rounded-lg px-2.5 py-1.5 mt-1">
                    Maximum replacement limit (3/3) reached — paused automatically to protect API credits.
                  </div>
                )}

                {job.rejection_reason && (
                  <div className="text-xs text-rose-300">Reason: {job.rejection_reason}</div>
                )}

                {job.last_error && (
                  <div className="text-xs text-rose-300 break-all">
                    [{job.error_code || 'error'}] {job.last_error}
                  </div>
                )}

                {job.youtube_url && (
                  <a
                    href={job.youtube_url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 text-xs font-bold text-emerald-400 hover:underline mt-1"
                  >
                    <ExternalLink className="w-3.5 h-3.5" />
                    {job.youtube_url}
                  </a>
                )}
              </div>

              {section === 'rejected' && (
                <button
                  type="button"
                  disabled={busyId === job.id}
                  onClick={() => {
                    if (window.confirm(`Permanently delete "${job.title || job.id}" and its stored video?`)) {
                      handleDelete(job.id);
                    }
                  }}
                  className="px-3 py-1.5 rounded-lg bg-red-600/25 hover:bg-red-600/40 border border-red-500/40 disabled:opacity-40 text-xs font-bold text-red-200 flex items-center gap-1.5 cursor-pointer"
                >
                  {busyId === job.id ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Trash2 className="w-3.5 h-3.5" />}
                  Delete
                </button>
              )}

              {section === 'approved_uploading' && (
                <div className="flex items-center gap-2 text-xs text-violet-200">
                  {['approved', 'queued', 'processing', 'uploading'].includes(job.status) ? (
                    <>
                      <Upload className="w-4 h-4 animate-bounce" />
                      <span>{job.status === 'uploading' ? 'Uploading to YouTube...' : 'Waiting for worker...'}</span>
                    </>
                  ) : (
                    <button
                      onClick={async () => {
                        await api.retryCloudJob(job.id);
                        await loadQueue(true);
                      }}
                      className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs font-bold text-white cursor-pointer"
                    >
                      Retry Upload
                    </button>
                  )}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
};
