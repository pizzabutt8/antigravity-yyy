import React, { useEffect, useState } from 'react';
import { CheckCircle2, KeyRound, Loader2, Lock, RotateCcw, ShieldCheck, AlertTriangle } from 'lucide-react';
import { api, getAdminToken, setAdminToken } from '../api';

export const GeminiKeySettings: React.FC = () => {
  const [tokenInput, setTokenInput] = useState(getAdminToken() || localStorage.getItem('lapemint_admin_token') || '');
  const [unlocked, setUnlocked] = useState(Boolean(getAdminToken() || localStorage.getItem('lapemint_admin_token')));
  const [status, setStatus] = useState<{
    table_ready: boolean;
    override_active: boolean;
    source: string;
    key_hint: string;
    updated_at: string | null;
  } | null>(null);
  const [apiKeyInput, setApiKeyInput] = useState('');
  const [testFirst, setTestFirst] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const loadStatus = async () => {
    const t = getAdminToken() || localStorage.getItem('lapemint_admin_token') || '';
    if (!t) {
      setUnlocked(false);
      return;
    }
    setAdminToken(t);
    try {
      const res = await api.getGeminiKeyStatus();
      setStatus(res);
      setUnlocked(true);
      setError('');
    } catch (err: any) {
      if (err?.status === 401) {
        setAdminToken('');
        setUnlocked(false);
        setError('Invalid Admin API token. Please unlock again.');
      } else {
        setError(err.message || 'Could not load Gemini key status.');
      }
    }
  };

  useEffect(() => {
    if (unlocked) loadStatus();
  }, [unlocked]);

  const handleUnlock = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!tokenInput.trim()) return;
    setAdminToken(tokenInput.trim());
    try {
      localStorage.setItem('lapemint_admin_token', tokenInput.trim());
    } catch {
      // ignore
    }
    await loadStatus();
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = apiKeyInput.trim();
    if (cleaned.length < 20) {
      setError('Please paste a valid Gemini API key (at least 20 characters).');
      return;
    }
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const res = await api.saveGeminiKey(cleaned, testFirst);
      setApiKeyInput('');
      setNotice(
        `Gemini API key saved (${res.key_hint})${
          res.models_visible ? ` · Verified live (${res.models_visible} models visible)` : ''
        }. Next GitHub Actions run uses it automatically.`
      );
      await loadStatus();
    } catch (err: any) {
      setError(err.message || 'Failed to save Gemini API key.');
    } finally {
      setBusy(false);
    }
  };

  const handleReset = async () => {
    if (!window.confirm('Remove the dashboard Gemini key override and fall back to the GitHub Actions GEMINI_API_KEY secret?')) {
      return;
    }
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await api.resetGeminiKey();
      setNotice('Reset to GitHub Actions GEMINI_API_KEY secret.');
      await loadStatus();
    } catch (err: any) {
      setError(err.message || 'Failed to reset Gemini key.');
    } finally {
      setBusy(false);
    }
  };

  if (!unlocked) {
    return (
      <form onSubmit={handleUnlock} className="max-w-md mx-auto rounded-2xl border border-slate-700 bg-slate-900/90 p-6 space-y-4">
        <div className="flex items-center gap-2 text-amber-300">
          <Lock className="w-5 h-5" />
          <h2 className="text-lg font-extrabold text-white">AI / Gemini Key — Admin Unlock</h2>
        </div>
        <p className="text-xs text-slate-400">
          Enter your Cloudflare Worker <code className="text-cyan-300">ADMIN_API_TOKEN</code> to update your Gemini API key securely.
        </p>
        {error && (
          <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-2.5 text-xs text-rose-200">{error}</div>
        )}
        <input
          type="password"
          value={tokenInput}
          onChange={(e) => setTokenInput(e.target.value)}
          placeholder="Paste ADMIN_API_TOKEN..."
          className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2.5 text-sm text-white"
        />
        <button
          type="submit"
          disabled={!tokenInput.trim()}
          className="w-full rounded-xl bg-amber-500 hover:bg-amber-400 disabled:opacity-40 py-2.5 text-xs font-extrabold text-slate-950 cursor-pointer"
        >
          Unlock AI Settings
        </button>
      </form>
    );
  }

  return (
    <div className="max-w-2xl space-y-4">
      <section className="rounded-2xl border border-slate-800 bg-slate-900/80 p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-lg font-extrabold text-white flex items-center gap-2">
              <KeyRound className="w-5 h-5 text-amber-400" />
              Google Gemini API Key
            </h2>
            <p className="text-xs text-slate-400 mt-0.5">
              Rotate your Gemini API key anytime — GitHub Actions automatically picks it up on the next run. Keys are never sent back to the browser.
            </p>
          </div>
          <span
            className={`px-2.5 py-1 rounded-full text-[11px] font-bold border ${
              status?.override_active
                ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30'
                : 'bg-sky-500/15 text-sky-300 border-sky-500/30'
            }`}
          >
            {status?.override_active ? `Dashboard Key Active (${status.key_hint})` : 'Using GitHub Secret'}
          </span>
        </div>

        {status && !status.table_ready && (
          <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-3 text-xs text-amber-200 flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 shrink-0" />
            <span>Supabase table <code>cloud_ai_keys</code> is not created yet — apply <code>supabase/cloud_ai_keys.sql</code> first.</span>
          </div>
        )}

        {error && (
          <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-200 flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {notice && (
          <div className="rounded-xl border border-emerald-500/40 bg-emerald-500/10 p-3 text-xs text-emerald-200 flex items-center gap-2">
            <CheckCircle2 className="w-4 h-4 shrink-0" />
            <span>{notice}</span>
          </div>
        )}

        <form onSubmit={handleSave} className="space-y-3">
          <div>
            <label className="text-xs font-semibold text-slate-300 block mb-1">New Gemini API Key</label>
            <input
              type="password"
              value={apiKeyInput}
              onChange={(e) => setApiKeyInput(e.target.value)}
              placeholder="Paste new AIza... or AQ... Gemini API key"
              autoComplete="off"
              className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2.5 text-sm text-white focus:border-amber-400 outline-none"
            />
          </div>

          <label className="flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
            <input
              type="checkbox"
              checked={testFirst}
              onChange={(e) => setTestFirst(e.target.checked)}
              className="accent-emerald-500"
            />
            <span>Verify key live with Google Gemini before saving (recommended)</span>
          </label>

          <div className="flex flex-wrap gap-2 pt-1">
            <button
              type="submit"
              disabled={busy || apiKeyInput.trim().length < 20}
              className="px-4 py-2.5 rounded-xl bg-amber-500 hover:bg-amber-400 disabled:opacity-40 text-slate-950 font-extrabold text-xs flex items-center gap-1.5 cursor-pointer"
            >
              {busy ? <Loader2 className="w-4 h-4 animate-spin" /> : <KeyRound className="w-4 h-4" />}
              {busy ? 'Verifying & Saving...' : 'Save & Test Key'}
            </button>

            {status?.override_active && (
              <button
                type="button"
                disabled={busy}
                onClick={handleReset}
                className="px-4 py-2.5 rounded-xl bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-slate-200 font-bold text-xs flex items-center gap-1.5 cursor-pointer"
              >
                <RotateCcw className="w-3.5 h-3.5" />
                Reset to GitHub Secret
              </button>
            )}
          </div>
        </form>

        {status?.updated_at && (
          <div className="text-[11px] text-slate-500">
            Last updated: {new Date(status.updated_at).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata' })} IST
          </div>
        )}
      </section>

      <section className="rounded-2xl border border-emerald-500/25 bg-emerald-500/5 p-4 text-xs text-emerald-200 flex items-start gap-2.5">
        <ShieldCheck className="w-4 h-4 shrink-0 mt-0.5 text-emerald-400" />
        <div className="space-y-1">
          <div className="font-bold">Security & Content Rules Active</div>
          <p className="text-emerald-200/80">
            • Stored in Supabase <code>public.cloud_ai_keys</code> (RLS enabled, <code>service_role</code> only) — never exposed to browsers.<br />
            • Temporary Gemini HTTP 503 spikes now auto-retry across fallback models with backoff.<br />
            • Zero-YouTuber-name filter active: topics & scripts naming any real-world creator (Techno Gamerz, Mythpat, Anshu Bisht, Dream, etc.) are automatically blocked.
          </p>
        </div>
      </section>
    </div>
  );
};
