import React, { useEffect, useState } from 'react';
import {
  BarChart3,
  ExternalLink,
  Flame,
  LogOut,
  RefreshCw,
  Search,
  Sparkles,
  UploadCloud,
} from 'lucide-react';
import { api } from '../api';

interface VidIQViewProps {
  onCreateFromTopic: (topicTitle: string) => void;
  onGoToConnectors: () => void;
}

export const VidIQView: React.FC<VidIQViewProps> = ({
  onCreateFromTopic,
  onGoToConnectors,
}) => {
  const [dash, setDash] = useState<any>(null);
  const [mode, setMode] = useState<'signin' | 'signup'>('signin');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [channelUrl, setChannelUrl] = useState('');

  const [kwQuery, setKwQuery] = useState('minecraft hindi');
  const [ideaCat, setIdeaCat] = useState('Minecraft Lores');
  const [keywords, setKeywords] = useState<any[]>([]);
  const [ideas, setIdeas] = useState<any[]>([]);

  // Direct Upload form
  const [upFile, setUpFile] = useState<File | null>(null);
  const [upTitle, setUpTitle] = useState('');
  const [upDesc, setUpDesc] = useState('#shorts #minecraft #hindishorts');
  const [upTags, setUpTags] = useState('minecraft, hindi shorts, gaming, facts');
  const [upPrivacy, setUpPrivacy] = useState('public');

  const [busy, setBusy] = useState('');
  const [msg, setMsg] = useState('');

  const load = async () => {
    const res = await api.getVidiqDashboard();
    setDash(res);
    if (res.youtube_channel_url) setChannelUrl(res.youtube_channel_url);
  };

  useEffect(() => {
    load().catch(() => {});
  }, []);

  const handleAuth = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy('auth');
    setMsg('');
    try {
      await api.vidiqAuth({ mode, email, password, channel_url: channelUrl });
      setPassword('');
      setMsg('✅ Signed in! All VidIQ-grade analytics, SEO, keywords & uploads active (0 credits).');
      await load();
    } catch (err: any) {
      setMsg(`⚠️ ${err.message}`);
    } finally {
      setBusy('');
    }
  };

  const handleRefreshChannel = async () => {
    setBusy('refresh');
    setMsg('Analyzing your YouTube channel videos, engagement & outlier scores...');
    try {
      await api.analyzeChannel('mine', channelUrl);
      await load();
      setMsg('✅ Channel analytics updated!');
    } catch (err: any) {
      setMsg(`⚠️ ${err.message}`);
    } finally {
      setBusy('');
    }
  };

  const handleKeywordSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy('kw');
    try {
      const res = await api.researchVidiqKeywords(kwQuery);
      setKeywords(res.keywords || []);
    } catch (err: any) {
      setMsg(`⚠️ ${err.message}`);
    } finally {
      setBusy('');
    }
  };

  const handleDailyIdeas = async () => {
    setBusy('ideas');
    try {
      const res = await api.getVidiqDailyIdeas(ideaCat);
      setIdeas(res.ideas || []);
    } finally {
      setBusy('');
    }
  };

  const handleDirectUpload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!upFile || !upTitle.trim()) return;
    setBusy('upload');
    setMsg('Uploading video directly to your YouTube channel...');
    try {
      const fd = new FormData();
      fd.append('file', upFile);
      fd.append('title', upTitle);
      fd.append('description', upDesc);
      fd.append('tags', upTags);
      fd.append('privacy_status', upPrivacy);
      const res = await api.uploadDirectToYoutube(fd);
      setMsg(`✅ Uploaded! Live URL: ${res.youtube_url}`);
      setUpFile(null);
      setUpTitle('');
      await load();
    } catch (err: any) {
      setMsg(`⚠️ ${err.message}`);
    } finally {
      setBusy('');
    }
  };

  if (!dash) {
    return <div className="p-6 text-xs text-slate-400">Loading VidIQ Growth Studio...</div>;
  }

  // Sign In / Sign Up Gate inside VidIQ tab
  if (!dash.signed_in) {
    return (
      <div className="p-6 max-w-lg mx-auto my-8 rounded-2xl bg-[#151b2b] border border-slate-800 shadow-2xl space-y-4">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <div className="w-9 h-9 rounded-xl bg-sky-500/20 border border-sky-400/40 flex items-center justify-center text-sky-400">
              <BarChart3 className="w-5 h-5" />
            </div>
            <div>
              <h2 className="text-lg font-extrabold text-white">VidIQ Growth Connector</h2>
              <p className="text-[11px] text-emerald-300 font-semibold">
                0 VidIQ Credits Required · Free Analytics, SEO & Uploads
              </p>
            </div>
          </div>
          <a
            href={mode === 'signup' ? 'https://app.vidiq.com/auth/signup' : 'https://app.vidiq.com/auth/login'}
            target="_blank"
            rel="noreferrer"
            className="text-[11px] text-sky-300 hover:underline flex items-center gap-1"
          >
            Official VidIQ <ExternalLink className="w-3 h-3" />
          </a>
        </div>

        {msg && <div className="p-2.5 rounded-xl bg-slate-800 text-xs text-amber-200">{msg}</div>}

        <div className="grid grid-cols-2 gap-1 bg-[#0d111a] p-1 rounded-xl border border-slate-800">
          <button
            type="button"
            onClick={() => setMode('signin')}
            className={`py-2 rounded-lg text-xs font-bold cursor-pointer ${
              mode === 'signin' ? 'bg-sky-500 text-slate-950' : 'text-slate-400'
            }`}
          >
            Sign In
          </button>
          <button
            type="button"
            onClick={() => setMode('signup')}
            className={`py-2 rounded-lg text-xs font-bold cursor-pointer ${
              mode === 'signup' ? 'bg-sky-500 text-slate-950' : 'text-slate-400'
            }`}
          >
            Sign Up (Free)
          </button>
        </div>

        <form onSubmit={handleAuth} className="space-y-3">
          <div>
            <label className="text-[11px] text-slate-400 block mb-1">Email</label>
            <input
              type="email"
              required
              placeholder="you@example.com"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="w-full px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
            />
          </div>
          <div>
            <label className="text-[11px] text-slate-400 block mb-1">Password</label>
            <input
              type="password"
              required
              placeholder="••••••••"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="w-full px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
            />
          </div>
          <div>
            <label className="text-[11px] text-slate-400 block mb-1">
              Your YouTube Channel URL or @handle
            </label>
            <input
              placeholder="https://youtube.com/@yourchannel"
              value={channelUrl}
              onChange={(e) => setChannelUrl(e.target.value)}
              className="w-full px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
            />
          </div>
          <button
            disabled={busy === 'auth'}
            type="submit"
            className="w-full py-2.5 rounded-xl bg-sky-500 hover:bg-sky-400 text-slate-950 font-extrabold text-xs cursor-pointer"
          >
            {busy === 'auth'
              ? 'Connecting & Analyzing...'
              : mode === 'signup'
              ? 'Sign Up & Connect Channel'
              : 'Sign In & Analyze Channel'}
          </button>
        </form>
      </div>
    );
  }

  const mine = dash.my_channel;
  const summary = mine?.analytics_summary || {};
  const readyVideos: any[] = dash.studio_ready_videos || [];

  return (
    <div className="p-5 max-w-7xl mx-auto space-y-5">
      {/* Header Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-xl font-extrabold text-white flex items-center gap-2">
              <BarChart3 className="w-5 h-5 text-sky-400" />
              VidIQ Growth & YouTube Analytics
            </h2>
            <span className="px-2.5 py-0.5 rounded-full bg-emerald-500/20 text-emerald-300 text-[10px] font-bold">
              0 Credits Used · {dash.account?.account_email}
            </span>
          </div>
          <p className="text-xs text-slate-400">
            Analyze your channel performance, find outliers, research live YouTube keywords, and upload directly — without spending VidIQ credits.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <input
            value={channelUrl}
            onChange={(e) => setChannelUrl(e.target.value)}
            placeholder="https://youtube.com/@yourchannel"
            className="px-3 py-1.5 rounded-xl bg-[#151b2b] border border-slate-700 text-xs text-white w-60"
          />
          <button
            disabled={busy === 'refresh'}
            onClick={handleRefreshChannel}
            className="px-3.5 py-1.5 rounded-xl bg-sky-500 hover:bg-sky-400 text-slate-950 text-xs font-bold flex items-center gap-1.5 cursor-pointer"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${busy === 'refresh' ? 'animate-spin' : ''}`} />
            Analyze My Channel
          </button>
          <button
            onClick={async () => {
              await api.vidiqSignout();
              await load();
            }}
            className="px-3 py-1.5 rounded-xl bg-slate-800 hover:bg-slate-700 text-xs text-slate-300 flex items-center gap-1 cursor-pointer"
          >
            <LogOut className="w-3.5 h-3.5" /> Sign Out
          </button>
        </div>
      </div>

      {msg && <div className="px-4 py-2.5 rounded-xl bg-[#162033] border border-slate-700 text-xs text-sky-200">{msg}</div>}

      {/* KPI Strip */}
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
        {[
          { label: 'Channel Videos', val: summary.total_videos ?? 0 },
          { label: 'Total Views', val: (summary.total_views ?? 0).toLocaleString() },
          { label: 'Avg Views / Video', val: (summary.avg_views ?? 0).toLocaleString() },
          { label: 'Avg SEO Score', val: `${mine?.avg_seo_score ?? 0}/100` },
          {
            label: 'Top Outlier',
            val: mine?.best_outlier ? `${mine.best_outlier.outlier_multiplier}x 🔥` : '-',
          },
          {
            label: 'YouTube Upload Auth',
            val: dash.oauth_connected ? 'OAuth Ready ✓' : 'Setup Needed',
            action: !dash.oauth_connected ? onGoToConnectors : undefined,
          },
        ].map((k, idx) => (
          <div
            key={idx}
            onClick={k.action}
            className={`rounded-2xl bg-[#151b2b] border border-slate-800 p-3.5 ${
              k.action ? 'cursor-pointer hover:border-amber-500/60' : ''
            }`}
          >
            <div className="text-[10.5px] font-semibold text-slate-400">{k.label}</div>
            <div className="text-lg font-extrabold text-white mt-1">{k.val}</div>
          </div>
        ))}
      </div>

      <div className="grid lg:grid-cols-2 gap-5">
        {/* Free Keyword Explorer (0 Credits) */}
        <div className="rounded-2xl bg-[#151b2b] border border-slate-800 p-4 space-y-3">
          <div className="flex items-center justify-between">
            <span className="text-sm font-extrabold text-white flex items-center gap-2">
              <Search className="w-4 h-4 text-sky-400" />
              Live Keyword & Opportunity Explorer (0 Credits)
            </span>
          </div>
          <form onSubmit={handleKeywordSearch} className="flex gap-2">
            <input
              value={kwQuery}
              onChange={(e) => setKwQuery(e.target.value)}
              placeholder="Search YouTube keywords (e.g. minecraft hindi)..."
              className="flex-1 px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
            />
            <button
              disabled={busy === 'kw'}
              type="submit"
              className="px-4 py-2 rounded-xl bg-sky-500 hover:bg-sky-400 text-slate-950 text-xs font-bold cursor-pointer"
            >
              {busy === 'kw' ? 'Scoring...' : 'Research'}
            </button>
          </form>

          <div className="max-h-64 overflow-y-auto space-y-1.5">
            {keywords.map((kw, i) => (
              <div key={i} className="p-2.5 rounded-xl bg-[#0e1320] border border-slate-800 flex items-center justify-between gap-2">
                <div className="min-w-0">
                  <div className="text-xs font-bold text-white truncate">{kw.keyword}</div>
                  <div className="text-[10.5px] text-slate-400">
                    Vol: {kw.search_volume_est} · Comp: {kw.competition} · {kw.hindi_short_angle}
                  </div>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  <span className="px-2 py-0.5 rounded-full bg-emerald-500/20 text-emerald-300 text-[10px] font-bold">
                    {kw.opportunity_score}/100
                  </span>
                  <button
                    onClick={() => onCreateFromTopic(kw.hindi_short_angle || kw.keyword)}
                    className="px-2.5 py-1 rounded-lg bg-amber-500 hover:bg-amber-400 text-slate-950 text-[10px] font-bold cursor-pointer"
                  >
                    Create
                  </button>
                </div>
              </div>
            ))}
            {keywords.length === 0 && (
              <div className="text-xs text-slate-500 py-4 text-center">
                Search any seed keyword to pull real YouTube autocomplete rankings & competition scores without VidIQ credits.
              </div>
            )}
          </div>
        </div>

        {/* Direct Video Uploader + Studio Publish Queue */}
        <div className="rounded-2xl bg-[#151b2b] border border-slate-800 p-4 space-y-3">
          <div className="flex items-center justify-between">
            <span className="text-sm font-extrabold text-white flex items-center gap-2">
              <UploadCloud className="w-4 h-4 text-red-400" />
              Upload Video to Connected YouTube Channel
            </span>
            {!dash.oauth_connected && (
              <button onClick={onGoToConnectors} className="text-[11px] text-amber-300 underline cursor-pointer">
                Connect Google OAuth first →
              </button>
            )}
          </div>

          <form onSubmit={handleDirectUpload} className="space-y-2.5">
            <input
              required
              placeholder="SEO Hindi Short Title (include 1 emoji, e.g. Herobrine Sach Mein Real Hai? 💀)"
              value={upTitle}
              onChange={(e) => setUpTitle(e.target.value)}
              className="w-full px-3 py-1.5 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
            />
            <div className="grid grid-cols-2 gap-2">
              <input
                placeholder="Comma-separated tags"
                value={upTags}
                onChange={(e) => setUpTags(e.target.value)}
                className="px-3 py-1.5 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
              />
              <select
                value={upPrivacy}
                onChange={(e) => setUpPrivacy(e.target.value)}
                className="px-3 py-1.5 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
              >
                <option value="public">Public</option>
                <option value="unlisted">Unlisted</option>
                <option value="private">Private</option>
              </select>
            </div>
            <textarea
              rows={2}
              value={upDesc}
              onChange={(e) => setUpDesc(e.target.value)}
              className="w-full px-3 py-1.5 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
            />
            <div className="flex items-center gap-2">
              <label className="flex-1 px-3 py-1.5 rounded-xl bg-[#0d111a] border border-dashed border-slate-700 text-xs text-slate-300 truncate cursor-pointer">
                {upFile ? upFile.name : 'Choose MP4 file to upload...'}
                <input
                  type="file"
                  accept="video/mp4,video/*"
                  className="hidden"
                  onChange={(e) => setUpFile(e.target.files?.[0] || null)}
                />
              </label>
              <button
                disabled={!upFile || busy === 'upload'}
                type="submit"
                className="px-4 py-2 rounded-xl bg-red-600 hover:bg-red-500 disabled:opacity-40 text-white text-xs font-bold cursor-pointer"
              >
                {busy === 'upload' ? 'Uploading...' : 'Upload to YouTube'}
              </button>
            </div>
          </form>

          {readyVideos.length > 0 && (
            <div className="pt-2 border-t border-slate-800 space-y-1.5 max-h-36 overflow-y-auto">
              <div className="text-[11px] font-bold text-slate-400">Ready Studio Shorts ({readyVideos.length})</div>
              {readyVideos.map((rv) => (
                <div key={rv.id} className="flex items-center justify-between gap-2 text-xs bg-[#0e1320] px-2.5 py-1.5 rounded-lg">
                  <span className="truncate text-slate-200">{rv.title}</span>
                  {rv.youtube_url ? (
                    <a href={rv.youtube_url} target="_blank" rel="noreferrer" className="text-emerald-300 text-[10px] font-bold">
                      Live ↗
                    </a>
                  ) : (
                    <button
                      onClick={async () => {
                        setBusy('pub_' + rv.id);
                        try {
                          const res = await api.publishProject(rv.id);
                          setMsg(`✅ Published: ${res.youtube_url}`);
                          await load();
                        } catch (err: any) {
                          setMsg(`⚠️ ${err.message}`);
                        } finally {
                          setBusy('');
                        }
                      }}
                      className="px-2 py-0.5 rounded bg-red-600 hover:bg-red-500 text-white text-[10px] font-bold cursor-pointer"
                    >
                      Publish
                    </button>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Daily Viral Ideas + Channel Outlier Audit Table */}
      <div className="rounded-2xl bg-[#151b2b] border border-slate-800 p-4 space-y-3">
        <div className="flex items-center justify-between">
          <span className="text-sm font-extrabold text-white flex items-center gap-2">
            <Flame className="w-4 h-4 text-amber-400" />
            Daily Viral Ideas & Your Channel Video Outliers (0 Credits)
          </span>
          <div className="flex items-center gap-2">
            <select
              value={ideaCat}
              onChange={(e) => setIdeaCat(e.target.value)}
              className="px-2.5 py-1.5 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
            >
              <option value="Minecraft Lores">📜 Minecraft Lores</option>
              <option value="Minecraft Mysteries">👻 Minecraft Mysteries</option>
              <option value="Gaming Facts">🔬 Gaming Facts</option>
              <option value="Shocking Experiments">⚡ Shocking Experiments</option>
              <option value="Horror Lore">💀 Horror Lore</option>
            </select>
            <button
              disabled={busy === 'ideas'}
              onClick={handleDailyIdeas}
              className="px-3 py-1.5 rounded-xl bg-amber-500 hover:bg-amber-400 text-slate-950 text-xs font-bold flex items-center gap-1 cursor-pointer"
            >
              <Sparkles className="w-3.5 h-3.5" />
              {busy === 'ideas' ? 'Generating...' : 'Generate Daily Ideas'}
            </button>
          </div>
        </div>

        {ideas.length > 0 && (
          <div className="grid md:grid-cols-3 gap-2.5 pb-2">
            {ideas.map((idItem, i) => (
              <div key={i} className="p-3 rounded-xl bg-[#0e1320] border border-amber-500/30 flex flex-col justify-between gap-2">
                <div>
                  <div className="flex items-center justify-between text-[10px] font-bold text-emerald-300 mb-1">
                    <span>{idItem.prediction} Prediction</span>
                    <span>Score {idItem.estimated_score}/100</span>
                  </div>
                  <div className="text-xs font-extrabold text-white">{idItem.title_hindi}</div>
                  <div className="text-[10.5px] text-slate-400 mt-1">{idItem.reason}</div>
                </div>
                <button
                  onClick={() => onCreateFromTopic(idItem.title_hindi)}
                  className="self-start px-2.5 py-1 rounded-lg bg-amber-500 text-slate-950 text-[10px] font-bold cursor-pointer"
                >
                  Produce Short Now
                </button>
              </div>
            ))}
          </div>
        )}

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="text-[10.5px] text-slate-400 border-b border-slate-800">
              <tr>
                <th className="py-2 pr-3">Video Title</th>
                <th className="py-2 px-3">Views</th>
                <th className="py-2 px-3">Outlier</th>
                <th className="py-2 px-3">SEO Score</th>
                <th className="py-2 px-3">Engagement</th>
                <th className="py-2 pl-3 text-right">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60">
              {(mine?.videos || []).slice(0, 20).map((v: any) => (
                <tr key={v.video_id} className="hover:bg-slate-800/30">
                  <td className="py-2 pr-3 font-semibold text-slate-200 max-w-md truncate">{v.title}</td>
                  <td className="py-2 px-3 text-slate-300">{Number(v.views || 0).toLocaleString()}</td>
                  <td className="py-2 px-3">
                    <span
                      className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                        v.outlier_multiplier >= 2
                          ? 'bg-amber-500/20 text-amber-300'
                          : 'bg-slate-800 text-slate-400'
                      }`}
                    >
                      {v.outlier_multiplier}x
                    </span>
                  </td>
                  <td className="py-2 px-3 text-emerald-300 font-bold">{v.seo_score}/100</td>
                  <td className="py-2 px-3 text-slate-400">{v.engagement_pct}%</td>
                  <td className="py-2 pl-3 text-right">
                    <button
                      onClick={() => onCreateFromTopic(v.title)}
                      className="px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 text-[10px] font-bold text-amber-300 cursor-pointer"
                    >
                      Remix in Hindi
                    </button>
                  </td>
                </tr>
              ))}
              {(!mine || mine.videos.length === 0) && (
                <tr>
                  <td colSpan={6} className="py-5 text-center text-slate-500">
                    Enter your YouTube channel URL above and click "Analyze My Channel" (or connect Google OAuth) to see every video's outlier & SEO analytics.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};
