import React, { useEffect, useState } from 'react';
import {
  Brain,
  Edit3,
  ExternalLink,
  Eye,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Trash2,
  TrendingUp,
  Users,
  Youtube,
} from 'lucide-react';
import { api } from '../api';
import { ChannelRecord } from '../types';

interface ChannelIntelViewProps {
  onCreateFromTopic: (topicTitle: string) => void;
}

export const ChannelIntelView: React.FC<ChannelIntelViewProps> = ({ onCreateFromTopic }) => {
  const [mine, setMine] = useState<ChannelRecord | null>(null);
  const [example, setExample] = useState<ChannelRecord | null>(null);
  const [myUrl, setMyUrl] = useState('');
  const [exUrl, setExUrl] = useState('https://www.youtube.com/@catkincraft');
  const [topics, setTopics] = useState<any[]>([]);
  const [researchCat, setResearchCat] = useState('Minecraft Mysteries');
  const [kairo, setKairo] = useState<any>({});

  // Full YouTube Video Manager & Audience Analytics state
  const [ytBundle, setYtBundle] = useState<any>(null);
  const [editingVid, setEditingVid] = useState<any>(null);
  const [editTitle, setEditTitle] = useState('');
  const [editDesc, setEditDesc] = useState('');
  const [editTags, setEditTags] = useState('');
  const [editPrivacy, setEditPrivacy] = useState('public');
  const [inspectVid, setInspectVid] = useState<any>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string>('');

  const [busy, setBusy] = useState('');
  const [msg, setMsg] = useState('');

  const load = async () => {
    const [chRes, kRes, ytRes] = await Promise.all([
      api.getChannels(),
      api.getKairoDirectives().catch(() => ({ directives: {} })),
      api.getYoutubeVideos(50).catch(() => null),
    ]);
    setMine(chRes.mine);
    setExample(chRes.example);
    if (chRes.mine?.url_or_handle) setMyUrl(chRes.mine.url_or_handle);
    if (chRes.example?.url_or_handle) setExUrl(chRes.example.url_or_handle);
    setKairo(kRes?.directives || {});
    if (ytRes) setYtBundle(ytRes);
  };

  useEffect(() => {
    load().catch(() => {});
  }, []);

  const analyze = async (role: 'mine' | 'example') => {
    setBusy(role);
    setMsg(`Scanning ${role === 'mine' ? 'your YouTube channel' : '@catkincraft'} videos & metrics...`);
    try {
      const res = await api.analyzeChannel(role, role === 'mine' ? myUrl : exUrl);
      setMine(res.mine);
      setExample(res.example);
      await load();
      setMsg('Channel analysis complete!');
    } catch (err: any) {
      setMsg(`Error: ${err.message}`);
    } finally {
      setBusy('');
    }
  };

  const handleRunKairo = async () => {
    setBusy('kairo');
    setMsg('Kairo is auditing your full YouTube channel, recent uploaded video & instructing all employees...');
    try {
      const res = await api.runKairoAnalyze();
      setKairo(res.directives || {});
      await load();
      setMsg('✅ Kairo audited your channel & briefed Nova, Echo, Max, Pixel, Mika/Rio, Vex, and Omar to improvise!');
    } catch (err: any) {
      setMsg(`Error: ${err.message}`);
    } finally {
      setBusy('');
    }
  };

  const handleResearch = async () => {
    setBusy('research');
    setMsg(`Nova is researching top ${researchCat} topics + @catkincraft winners...`);
    try {
      const res = await api.researchTopics(researchCat, 5);
      setTopics(res.topics || []);
      setMsg(`Generated 5 ranked ${researchCat} Shorts topics!`);
    } catch (err: any) {
      setMsg(`Error: ${err.message}`);
    } finally {
      setBusy('');
    }
  };

  const handle1ClickGoogleGrant = async () => {
    setBusy('grant');
    setMsg('Opening Google Sign-In window so you can grant Upload/Edit/Delete/Analytics access...');
    try {
      const res = await api.startYoutubeOAuth();
      window.open(res.auth_url, '_blank', 'noopener,noreferrer');
      setMsg('✅ Opened Google OAuth window (http://localhost:8000/api/connectors/youtube/oauth/callback). Complete login, then click Refresh!');
    } catch (err: any) {
      setMsg(`⚠️ ${err.message}`);
    } finally {
      setBusy('');
    }
  };

  const openEditModal = (v: any) => {
    setEditingVid(v);
    setEditTitle(v.title || '');
    setEditDesc(v.description || '');
    setEditTags(Array.isArray(v.tags) ? v.tags.join(', ') : '');
    setEditPrivacy(v.privacy_status || 'public');
  };

  const handleSaveEdit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingVid) return;
    setBusy('edit_vid');
    try {
      await api.editYoutubeVideo(editingVid.video_id, {
        title: editTitle,
        description: editDesc,
        tags: editTags.split(',').map((t) => t.trim()).filter(Boolean),
        privacy_status: editPrivacy,
      });
      setMsg(`✅ Updated "${editTitle}" on YouTube!`);
      setEditingVid(null);
      await load();
    } catch (err: any) {
      setMsg(`⚠️ ${err.message}`);
    } finally {
      setBusy('');
    }
  };

  const handleDeleteVideo = async (videoId: string) => {
    setBusy('del_' + videoId);
    try {
      await api.deleteYoutubeVideo(videoId);
      setMsg('✅ Deleted video from YouTube channel.');
      setConfirmDeleteId('');
      await load();
    } catch (err: any) {
      setMsg(`⚠️ ${err.message}`);
    } finally {
      setBusy('');
    }
  };

  const managedVideos = ytBundle?.videos || mine?.videos || [];
  const audience = ytBundle?.audience || {};

  return (
    <div className="p-5 max-w-7xl mx-auto space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-extrabold text-white flex items-center gap-2">
            <TrendingUp className="w-5 h-5 text-cyan-400" />
            YouTube Channel Hub, Kairo Coach & Full Video Manager
          </h2>
          <p className="text-xs text-slate-400">
            Kairo audits your channel & most recent uploads to force every employee to improvise, while letting you inspect, edit & delete videos.
          </p>
        </div>
        <div className="flex flex-wrap gap-2 items-center">
          <select
            value={researchCat}
            onChange={(e) => setResearchCat(e.target.value)}
            className="px-3 py-2 rounded-xl bg-[#151b2b] border border-slate-700 text-xs text-white"
          >
            <option value="Minecraft Mysteries">👻 Minecraft Mysteries</option>
            <option value="Minecraft Lores">📜 Minecraft Lores</option>
            <option value="Gaming Facts">🔬 Gaming Facts</option>
            <option value="Shocking Experiments">⚡ Shocking Experiments</option>
            <option value="Horror Lore">💀 Horror Lore</option>
          </select>
          <button
            disabled={!!busy}
            onClick={handleRunKairo}
            className="px-4 py-2 rounded-xl bg-gradient-to-r from-sky-500 to-indigo-600 hover:from-sky-400 hover:to-indigo-500 text-white text-xs font-bold flex items-center gap-1.5 cursor-pointer"
          >
            <Brain className="w-3.5 h-3.5" />
            {busy === 'kairo' ? 'Kairo Auditing...' : 'Kairo Audit & Coach All Employees'}
          </button>
          <button
            disabled={!!busy}
            onClick={handleResearch}
            className="px-4 py-2 rounded-xl bg-gradient-to-r from-cyan-500 to-blue-600 hover:from-cyan-400 hover:to-blue-500 text-white text-xs font-bold flex items-center gap-1.5 cursor-pointer"
          >
            <Sparkles className="w-3.5 h-3.5" />
            {busy === 'research' ? 'Researching...' : 'Research Next 5 Viral Topics'}
          </button>
        </div>
      </div>

      {msg && <div className="px-4 py-2 rounded-xl bg-slate-800 text-xs text-cyan-200">{msg}</div>}

      {/* KAIRO CHANNEL STRATEGIST & FORCED TEAM DIRECTIVES */}
      <div className="rounded-2xl bg-[#151b2b] border border-sky-500/40 p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <span className="px-2.5 py-0.5 rounded-full bg-sky-500/20 text-sky-300 text-[10px] font-extrabold">
              EMPLOYEE #10 · KAIRO
            </span>
            <h3 className="text-sm font-extrabold text-white">Channel Audit & Mandatory Team Directives</h3>
          </div>
          {kairo?.analyzed_at && (
            <span className="text-[10.5px] text-slate-400">
              Audited {kairo.total_videos_analyzed || 0} videos · Avg {(kairo.avg_views || 0).toLocaleString()} views
            </span>
          )}
        </div>

        {kairo?.echo_instruction ? (
          <div className="space-y-3">
            <div className="grid md:grid-cols-2 gap-3 text-xs">
              <div className="p-3 rounded-xl bg-[#0e1320] border border-slate-800">
                <div className="font-bold text-amber-300 mb-1">Recent Upload Analysis</div>
                <p className="text-slate-300">{kairo.recent_video_verdict}</p>
              </div>
              <div className="p-3 rounded-xl bg-[#0e1320] border border-slate-800">
                <div className="font-bold text-cyan-300 mb-1">Full Channel & Audience Diagnosis</div>
                <p className="text-slate-300">{kairo.channel_diagnosis}</p>
              </div>
            </div>

            <div className="grid md:grid-cols-3 gap-2.5 text-[11px]">
              {[
                { name: 'Nova (Researcher)', text: kairo.nova_instruction },
                { name: 'Echo (Scriptwriter)', text: kairo.echo_instruction },
                { name: 'Max (Quality Gate)', text: kairo.max_instruction },
                { name: 'Pixel & Mika/Rio (Visuals)', text: kairo.pixel_visual_instruction },
                { name: 'Vex (Video Editor)', text: kairo.vex_editor_instruction },
                { name: 'Omar (Director)', text: kairo.omar_director_instruction },
              ].map((item) => (
                <div key={item.name} className="p-2.5 rounded-xl bg-[#0f1627] border border-slate-800/90">
                  <div className="font-bold text-sky-300 mb-0.5">{item.name}</div>
                  <div className="text-slate-300 leading-snug">{item.text}</div>
                </div>
              ))}
            </div>

            {Array.isArray(kairo.must_fix_rules) && kairo.must_fix_rules.length > 0 && (
              <div className="flex flex-wrap gap-1.5">
                {kairo.must_fix_rules.map((r: string, idx: number) => (
                  <span key={idx} className="px-2.5 py-1 rounded-lg bg-amber-500/15 border border-amber-500/30 text-amber-200 text-[10.5px] font-semibold">
                    Must Fix: {r}
                  </span>
                ))}
              </div>
            )}
          </div>
        ) : (
          <div className="text-xs text-slate-400">
            Click <b>"Kairo Audit & Coach All Employees"</b> above (or generate any new Short) so Kairo scans your channel, evaluates your most recent upload, and forces every employee to improvise!
          </div>
        )}
      </div>

      {/* Topic Suggestions from Nova */}
      {topics.length > 0 && (
        <div className="rounded-2xl bg-[#151b2b] border border-cyan-500/40 p-4 space-y-3">
          <div className="text-sm font-bold text-cyan-300">Nova's Ranked Hindi Topic Pitches (Improvised with Kairo)</div>
          <div className="grid md:grid-cols-2 gap-3">
            {topics.map((t, i) => (
              <div key={i} className="p-3 rounded-xl bg-[#0e1320] border border-slate-800 flex flex-col justify-between gap-2">
                <div>
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-sm font-extrabold text-white">{t.title_hindi}</span>
                    <span className="px-2 py-0.5 rounded-full bg-emerald-500/20 text-emerald-300 text-[10px] font-bold">
                      Score {t.predicted_score}/10
                    </span>
                  </div>
                  <p className="text-xs text-slate-300 mt-1">{t.topic_core}</p>
                  <p className="text-[11px] text-amber-300 mt-1">Hook: "{t.hook_angle}"</p>
                  <p className="text-[10.5px] text-slate-400 mt-0.5">{t.why_viral}</p>
                </div>
                <button
                  onClick={() => onCreateFromTopic(t.title_hindi)}
                  className="self-start px-3 py-1 rounded-lg bg-amber-500 hover:bg-amber-400 text-slate-950 text-[11px] font-bold cursor-pointer"
                >
                  Produce This Short Now
                </button>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* FULL YOUTUBE VIDEOS & AUDIENCE MANAGER */}
      <div className="rounded-2xl bg-[#151b2b] border border-slate-800 p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h3 className="text-sm font-extrabold text-white flex items-center gap-2">
              <Youtube className="w-4 h-4 text-red-500" />
              All Channel Videos, Audience & Live Controls ({managedVideos.length} videos)
            </h3>
            <p className="text-[11px] text-slate-400">
              {ytBundle?.oauth_connected
                ? 'Full Google API Permissions Active: Inspect, Edit Title/Description/Tags/Privacy, Upload & Delete live YouTube videos.'
                : 'Showing scraped public channel analytics. Grant 1-Click Google Permissions to unlock live Edit, Delete & Private Audience Retention.'}
            </p>
          </div>
          {!ytBundle?.oauth_connected ? (
            <button
              disabled={busy === 'grant'}
              onClick={handle1ClickGoogleGrant}
              className="px-3.5 py-1.5 rounded-xl bg-red-600 hover:bg-red-500 text-white text-xs font-bold flex items-center gap-1.5 cursor-pointer"
            >
              <ShieldCheck className="w-3.5 h-3.5" />
              {busy === 'grant' ? 'Authorize in Browser...' : '1-Click Google Access (Edit/Delete/Upload)'}
            </button>
          ) : (
            <span className="px-3 py-1 rounded-full bg-emerald-500/20 text-emerald-300 text-xs font-bold">
              Full YouTube API Connected
            </span>
          )}
        </div>

        {(audience.countries?.length > 0 || audience.demographics?.length > 0) && (
          <div className="grid md:grid-cols-2 gap-3 p-3 rounded-xl bg-[#0e1320] border border-slate-800 text-xs">
            <div>
              <div className="font-bold text-cyan-300 flex items-center gap-1.5 mb-1.5">
                <Users className="w-3.5 h-3.5" /> Top Audience Countries
              </div>
              <div className="flex flex-wrap gap-1.5">
                {(audience.countries || []).map((c: any, idx: number) => (
                  <span key={idx} className="px-2 py-0.5 rounded bg-slate-800 text-slate-200 text-[10.5px]">
                    {c.country}: <b>{Number(c.views).toLocaleString()}</b> views
                  </span>
                ))}
              </div>
            </div>
            <div>
              <div className="font-bold text-amber-300 mb-1.5">Audience Age & Gender Breakdown</div>
              <div className="flex flex-wrap gap-1.5">
                {(audience.demographics || []).slice(0, 6).map((d: any, idx: number) => (
                  <span key={idx} className="px-2 py-0.5 rounded bg-slate-800 text-slate-200 text-[10.5px]">
                    {d.age_group?.replace('age', '')} {d.gender}: <b>{d.pct}%</b>
                  </span>
                ))}
              </div>
            </div>
          </div>
        )}

        <div className="max-h-96 overflow-y-auto space-y-2">
          {managedVideos.map((v: any) => (
            <div key={v.video_id} className="p-2.5 rounded-xl bg-[#101524] border border-slate-800/70 flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-3 min-w-0 flex-1">
                {v.thumbnail && (
                  <img src={v.thumbnail} alt="" className="w-16 h-10 object-cover rounded-lg shrink-0" />
                )}
                <div className="min-w-0">
                  <div className="text-xs font-bold text-white truncate">{v.title}</div>
                  <div className="text-[10.5px] text-slate-400 flex flex-wrap gap-2 mt-0.5">
                    <span className="text-emerald-300 font-semibold">{Number(v.views || 0).toLocaleString()} views</span>
                    {v.likes !== undefined && <span>{Number(v.likes).toLocaleString()} likes</span>}
                    {v.comments !== undefined && <span>{Number(v.comments).toLocaleString()} comments</span>}
                    {v.avg_view_percentage && <span className="text-amber-300">Retention: {v.avg_view_percentage}%</span>}
                    {v.privacy_status && <span className="uppercase text-slate-500">{v.privacy_status}</span>}
                  </div>
                </div>
              </div>

              <div className="flex items-center gap-1.5 shrink-0">
                <button
                  onClick={() => setInspectVid(v)}
                  className="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-[10.5px] font-semibold flex items-center gap-1 cursor-pointer"
                >
                  <Eye className="w-3 h-3" /> Analyze
                </button>
                <button
                  onClick={() => openEditModal(v)}
                  className="px-2.5 py-1 rounded-lg bg-sky-500/20 hover:bg-sky-500/30 text-sky-300 text-[10.5px] font-semibold flex items-center gap-1 cursor-pointer"
                >
                  <Edit3 className="w-3 h-3" /> Edit
                </button>
                {confirmDeleteId === v.video_id ? (
                  <button
                    disabled={busy === 'del_' + v.video_id}
                    onClick={() => handleDeleteVideo(v.video_id)}
                    className="px-2.5 py-1 rounded-lg bg-rose-600 text-white text-[10.5px] font-bold cursor-pointer"
                  >
                    Confirm Delete?
                  </button>
                ) : (
                  <button
                    onClick={() => setConfirmDeleteId(v.video_id)}
                    className="px-2.5 py-1 rounded-lg bg-rose-500/15 hover:bg-rose-500/30 text-rose-300 text-[10.5px] font-semibold flex items-center gap-1 cursor-pointer"
                  >
                    <Trash2 className="w-3 h-3" /> Delete
                  </button>
                )}
                {v.url && (
                  <a href={v.url} target="_blank" rel="noreferrer" className="p-1 text-slate-400 hover:text-white">
                    <ExternalLink className="w-3.5 h-3.5" />
                  </a>
                )}
              </div>
            </div>
          ))}
          {managedVideos.length === 0 && (
            <div className="text-xs text-slate-500 py-5 text-center">
              Sign Up / Connect your YouTube Channel below or in Connectors to list, inspect, edit & delete all videos.
            </div>
          )}
        </div>
      </div>

      {/* Two Channel Cards: Mine vs Example (@catkincraft) */}
      <div className="grid lg:grid-cols-2 gap-5">
        <div className="rounded-2xl bg-[#151b2b] border border-slate-800 p-4 space-y-3">
          <div className="flex items-center justify-between">
            <span className="text-sm font-extrabold text-white flex items-center gap-2">
              <Youtube className="w-4 h-4 text-red-500" />
              My YouTube Channel Scanner
            </span>
            {mine?.last_analyzed_at && (
              <span className="text-[10px] text-slate-400">
                {mine.analytics_summary?.total_videos || 0} videos · Avg {(mine.analytics_summary?.avg_views || 0).toLocaleString()} views
              </span>
            )}
          </div>
          <div className="flex gap-2">
            <input
              value={myUrl}
              onChange={(e) => setMyUrl(e.target.value)}
              placeholder="https://youtube.com/@yourchannel"
              className="flex-1 px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
            />
            <button
              disabled={!!busy}
              onClick={() => analyze('mine')}
              className="px-3.5 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-xs font-bold text-white flex items-center gap-1 cursor-pointer"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${busy === 'mine' ? 'animate-spin' : ''}`} />
              Analyze Mine
            </button>
          </div>
        </div>

        <div className="rounded-2xl bg-[#151b2b] border border-slate-800 p-4 space-y-3">
          <div className="flex items-center justify-between">
            <span className="text-sm font-extrabold text-white flex items-center gap-2">
              <Youtube className="w-4 h-4 text-amber-400" />
              Example Style Channel ({example?.title || 'Catkin Craft'})
            </span>
            <span className="text-[10px] text-amber-300">{example?.videos?.length || 0} videos indexed</span>
          </div>
          <div className="flex gap-2">
            <input
              value={exUrl}
              onChange={(e) => setExUrl(e.target.value)}
              className="flex-1 px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
            />
            <button
              disabled={!!busy}
              onClick={() => analyze('example')}
              className="px-3.5 py-2 rounded-xl bg-amber-500 hover:bg-amber-400 text-slate-950 text-xs font-bold flex items-center gap-1 cursor-pointer"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${busy === 'example' ? 'animate-spin' : ''}`} />
              Deep Scan
            </button>
          </div>
        </div>
      </div>

      {/* Inspect Video Modal */}
      {inspectVid && (
        <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4" onClick={() => setInspectVid(null)}>
          <div className="bg-[#151b2b] border border-slate-700 rounded-2xl max-w-lg w-full p-5 space-y-3" onClick={(e) => e.stopPropagation()}>
            <div className="flex justify-between items-center">
              <h3 className="text-sm font-extrabold text-white">{inspectVid.title}</h3>
              <button onClick={() => setInspectVid(null)} className="text-xs text-slate-400 hover:text-white cursor-pointer">Close</button>
            </div>
            <div className="grid grid-cols-3 gap-2 text-center text-xs">
              <div className="p-2.5 rounded-xl bg-[#0e1320]">
                <div className="text-slate-400 text-[10px]">Views</div>
                <div className="font-bold text-white">{Number(inspectVid.views || 0).toLocaleString()}</div>
              </div>
              <div className="p-2.5 rounded-xl bg-[#0e1320]">
                <div className="text-slate-400 text-[10px]">Likes</div>
                <div className="font-bold text-emerald-300">{Number(inspectVid.likes || 0).toLocaleString()}</div>
              </div>
              <div className="p-2.5 rounded-xl bg-[#0e1320]">
                <div className="text-slate-400 text-[10px]">Retention</div>
                <div className="font-bold text-amber-300">{inspectVid.avg_view_percentage ? `${inspectVid.avg_view_percentage}%` : 'OAuth Req'}</div>
              </div>
            </div>
            <div className="text-xs text-slate-300 whitespace-pre-wrap max-h-40 overflow-y-auto bg-[#0e1320] p-3 rounded-xl">
              {inspectVid.description || 'No description fetched yet.'}
            </div>
          </div>
        </div>
      )}

      {/* Edit Video Modal */}
      {editingVid && (
        <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4" onClick={() => setEditingVid(null)}>
          <form onSubmit={handleSaveEdit} className="bg-[#151b2b] border border-slate-700 rounded-2xl max-w-lg w-full p-5 space-y-3" onClick={(e) => e.stopPropagation()}>
            <div className="flex justify-between items-center">
              <h3 className="text-sm font-extrabold text-white">Edit YouTube Video Metadata</h3>
              <button type="button" onClick={() => setEditingVid(null)} className="text-xs text-slate-400 hover:text-white cursor-pointer">Close</button>
            </div>
            <input
              required
              value={editTitle}
              onChange={(e) => setEditTitle(e.target.value)}
              placeholder="Video Title"
              className="w-full px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
            />
            <textarea
              rows={4}
              value={editDesc}
              onChange={(e) => setEditDesc(e.target.value)}
              placeholder="Video Description"
              className="w-full px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
            />
            <div className="grid grid-cols-2 gap-2">
              <input
                value={editTags}
                onChange={(e) => setEditTags(e.target.value)}
                placeholder="Tags (comma-separated)"
                className="px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
              />
              <select
                value={editPrivacy}
                onChange={(e) => setEditPrivacy(e.target.value)}
                className="px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
              >
                <option value="public">Public</option>
                <option value="unlisted">Unlisted</option>
                <option value="private">Private</option>
              </select>
            </div>
            <button
              disabled={busy === 'edit_vid'}
              type="submit"
              className="w-full py-2 rounded-xl bg-sky-500 hover:bg-sky-400 text-slate-950 text-xs font-extrabold cursor-pointer"
            >
              {busy === 'edit_vid' ? 'Saving to YouTube...' : 'Save Changes Live to YouTube'}
            </button>
          </form>
        </div>
      )}
    </div>
  );
};
