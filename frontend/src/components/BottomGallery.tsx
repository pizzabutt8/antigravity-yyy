import React, { useEffect, useState } from 'react';
import { Calendar, CheckCircle2, Clock, ExternalLink, Gauge, Play, Sparkles, Tag, Trash2, UploadCloud, X } from 'lucide-react';
import { api } from '../api';
import { ActivityLog, AtlasAudienceWindows, ProjectItem } from '../types';

export interface PublishOptions {
  mode?: 'auto' | 'public' | 'scheduled';
  privacy_status?: string;
  publish_at_iso?: string | null;
  title?: string;
  description?: string;
  tags?: string[];
}

interface BottomGalleryProps {
  logs: ActivityLog[];
  projects: ProjectItem[];
  galleryTab: 'gallery' | 'in_progress' | 'rejected';
  selectedProject: ProjectItem | null;
  onSelectProject: (p: ProjectItem | null) => void;
  onPublishYouTube: (id: string, opts?: PublishOptions) => void;
  onRejectProject: (id: string) => void;
  publishingId: string | null;
}

export const BottomGallery: React.FC<BottomGalleryProps> = ({
  logs,
  projects,
  galleryTab,
  selectedProject,
  onSelectProject,
  onPublishYouTube,
  onRejectProject,
  publishingId,
}) => {
  const [editSpeed, setEditSpeed] = useState(1.0);
  const [applyingSpeed, setApplyingSpeed] = useState(false);
  const [speedMsg, setSpeedMsg] = useState('');
  const [videoNonce, setVideoNonce] = useState(0);

  const [seoTitle, setSeoTitle] = useState('');
  const [seoDesc, setSeoDesc] = useState('');
  const [seoTagsText, setSeoTagsText] = useState('');
  const [seoKeywords, setSeoKeywords] = useState<string[]>([]);
  const [seoEntities, setSeoEntities] = useState<string[]>([]);
  const [seoReasoning, setSeoReasoning] = useState('');
  const [audienceInfo, setAudienceInfo] = useState<AtlasAudienceWindows | null>(null);
  const [analyzingSeo, setAnalyzingSeo] = useState(false);

  useEffect(() => {
    setEditSpeed(Number(selectedProject?.video_speed || 1.0));
    setSpeedMsg('');
    setVideoNonce(Date.now());

    if (selectedProject) {
      const s = selectedProject.seo;
      setSeoTitle(s?.seo_title || selectedProject.title || '');
      setSeoDesc(s?.seo_description || '');
      setSeoTagsText((s?.seo_tags || []).join(', '));
      setSeoKeywords(s?.seo_keywords || []);
      setSeoEntities(s?.detected_entities || []);
      setSeoReasoning(s?.seo_reasoning || '');
      setAudienceInfo(s?.audience || null);

      if (!s?.audience && selectedProject.video_path && !selectedProject.youtube_url) {
        api
          .getAtlasAudienceWindows(false)
          .then((win) => setAudienceInfo(win))
          .catch(() => {});
      }
    }
  }, [selectedProject?.id, selectedProject?.seo?.analyzed_at]);

  const handleAtlasAnalyze = async () => {
    if (!selectedProject) return;
    setAnalyzingSeo(true);
    try {
      const strategy = await api.atlasAnalyzeProject(selectedProject.id);
      setSeoTitle(strategy.seo_title || selectedProject.title);
      setSeoDesc(strategy.seo_description || '');
      setSeoTagsText((strategy.seo_tags || []).join(', '));
      setSeoKeywords(strategy.seo_keywords || []);
      setSeoEntities(strategy.detected_entities || []);
      setSeoReasoning(strategy.seo_reasoning || '');
      setAudienceInfo(strategy.audience || null);
      onSelectProject({ ...selectedProject, seo: strategy });
    } catch (err: any) {
      setSeoReasoning(`Atlas analyze error: ${err.message}`);
    } finally {
      setAnalyzingSeo(false);
    }
  };

  const handleApplyFinalSpeed = async () => {
    if (!selectedProject) return;
    setApplyingSpeed(true);
    setSpeedMsg('Vex rendering speeded final video...');
    try {
      const res = await api.setProjectSpeed(selectedProject.id, editSpeed);
      setVideoNonce(Date.now());
      onSelectProject({
        ...selectedProject,
        video_speed: res.video_speed,
        duration_sec: res.duration_sec,
      });
      setSpeedMsg(`Final video updated to ${res.video_speed.toFixed(2)}x (${res.duration_sec.toFixed(1)}s) — ready for YouTube upload!`);
    } catch (err: any) {
      setSpeedMsg(`Error: ${err.message}`);
    } finally {
      setApplyingSpeed(false);
    }
  };
  const filtered = projects.filter((p) => {
    if (galleryTab === 'gallery') return p.status === 'gallery' || p.status === 'published';
    if (galleryTab === 'in_progress') return !['gallery', 'published', 'rejected'].includes(p.status);
    return p.status === 'rejected';
  });

  return (
    <>
      <div className="flex flex-col gap-2.5 mt-3">
        {/* Live Activity Ticker matching the video */}
        <div className="rounded-xl bg-[#141a29] border border-slate-800/90 px-3.5 py-2 max-h-20 overflow-y-auto space-y-0.5">
          {logs.length === 0 ? (
            <div className="text-[11px] text-slate-500">Studio initialized. Connect APIs and click "Create Next Hindi Short".</div>
          ) : (
            logs.slice(0, 8).map((log) => (
              <div key={log.id} className="text-[11px] flex items-center gap-2">
                <span
                  className={`font-bold shrink-0 ${
                    log.level === 'error'
                      ? 'text-rose-400'
                      : log.level === 'warn'
                      ? 'text-amber-400'
                      : 'text-emerald-400'
                  }`}
                >
                  [{log.agent}]
                </span>
                <span className="text-slate-300 truncate">{log.message}</span>
              </div>
            ))
          )}
        </div>

        {/* Horizontal Scrollable Production-Ready Cards */}
        <div className="flex gap-3 overflow-x-auto pb-2">
          {filtered.length === 0 ? (
            <div className="w-full py-6 text-center text-xs text-slate-500 rounded-2xl bg-[#141a29]/60 border border-dashed border-slate-800">
              No videos in {galleryTab.replace('_', ' ')} yet.
            </div>
          ) : (
            filtered.map((proj) => {
              const isReady = proj.status === 'gallery' || proj.status === 'published';
              const isRejected = proj.status === 'rejected';
              return (
                <div
                  key={proj.id}
                  onClick={() => onSelectProject(proj)}
                  className="w-36 shrink-0 rounded-2xl bg-[#161d2f] border border-slate-800 hover:border-amber-500/60 transition-all overflow-hidden cursor-pointer group shadow-md"
                >
                  <div className="px-2 py-1 text-[9.5px] font-bold flex items-center justify-between bg-[#111624]">
                    {isReady ? (
                      <span className="text-emerald-400 flex items-center gap-1">
                        <CheckCircle2 className="w-3 h-3" />
                        {proj.publish_status === 'published' ? 'Published' : 'Production ready'}
                      </span>
                    ) : isRejected ? (
                      <span className="text-rose-400">✕ Rejected</span>
                    ) : (
                      <span className="text-amber-300 truncate">{proj.current_stage} {proj.stage_progress}%</span>
                    )}
                  </div>

                  <div className="aspect-[9/14] bg-[#0b0f18] relative flex items-center justify-center overflow-hidden">
                    {proj.thumb_path ? (
                      <img
                        src={`/api/media/project/${proj.id}/thumb`}
                        alt={proj.title}
                        className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-300"
                      />
                    ) : (
                      <div className="p-2 text-center text-[10px] text-slate-500">
                        {isRejected ? proj.rejection_reason : proj.stage_detail || 'Processing...'}
                      </div>
                    )}
                    {isReady && (
                      <div className="absolute inset-0 bg-black/25 group-hover:bg-black/40 flex items-center justify-center transition-colors">
                        <div className="w-9 h-9 rounded-full bg-white/90 text-slate-950 flex items-center justify-center shadow-lg">
                          <Play className="w-4 h-4 fill-current ml-0.5" />
                        </div>
                      </div>
                    )}
                    <div className="absolute bottom-0 inset-x-0 bg-gradient-to-t from-black/90 via-black/55 to-transparent p-2">
                      <div className="text-[11px] font-bold text-white leading-tight line-clamp-2">
                        {proj.title}
                      </div>
                    </div>
                  </div>
                </div>
              );
            })
          )}
        </div>
      </div>

      {/* Video Player & Inspector Modal matching the video */}
      {selectedProject && (
        <div
          className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4"
          onClick={() => onSelectProject(null)}
        >
          <div
            className="bg-[#141a29] border border-slate-700 rounded-2xl max-w-4xl w-full max-h-[92vh] overflow-hidden flex flex-col md:flex-row shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            {/* Left: 9:16 Video Player */}
            <div className="md:w-[340px] bg-black flex flex-col items-center justify-center p-3 shrink-0">
              {selectedProject.video_path ? (
                <video
                  key={`${selectedProject.id}-${videoNonce}`}
                  src={`/api/media/project/${selectedProject.id}/video?v=${videoNonce}`}
                  controls
                  autoPlay
                  className="w-full max-h-[75vh] rounded-xl bg-black"
                />
              ) : (
                <div className="text-xs text-slate-400 p-8 text-center">
                  {selectedProject.rejection_reason || 'Video is still rendering or was cleaned up by Zed.'}
                </div>
              )}
            </div>

            {/* Right: Metadata, Beat-Image Timeline & YouTube Publish */}
            <div className="flex-1 p-5 flex flex-col overflow-y-auto">
              <div className="flex items-start justify-between gap-3 pb-3 border-b border-slate-800">
                <div>
                  <div className="text-[11px] font-bold text-amber-400 uppercase tracking-wider">
                    {selectedProject.category} · {selectedProject.duration_sec?.toFixed(1) || '0'}s · Score{' '}
                    {selectedProject.quality_score || '-'}/10
                  </div>
                  <h3 className="text-lg font-extrabold text-white mt-0.5">{selectedProject.title}</h3>
                </div>
                <button
                  onClick={() => onSelectProject(null)}
                  className="px-3 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs font-semibold text-slate-200 flex items-center gap-1 cursor-pointer"
                >
                  <X className="w-3.5 h-3.5" /> Close
                </button>
              </div>

              <div className="flex flex-wrap gap-2 my-3">
                {selectedProject.youtube_url ? (
                  <a
                    href={selectedProject.youtube_url}
                    target="_blank"
                    rel="noreferrer"
                    className={`px-3 py-1.5 rounded-xl border text-xs font-bold flex items-center gap-1.5 ${
                      selectedProject.publish_status === 'scheduled'
                        ? 'bg-amber-600/20 border-amber-500/40 text-amber-300'
                        : 'bg-emerald-600/20 border-emerald-500/40 text-emerald-300'
                    }`}
                  >
                    <ExternalLink className="w-3.5 h-3.5" />
                    {selectedProject.publish_status === 'scheduled' && selectedProject.scheduled_for
                      ? `Scheduled on YouTube (${new Date(selectedProject.scheduled_for).toLocaleString()})`
                      : 'Published on YouTube'}
                  </a>
                ) : null}

                {selectedProject.status !== 'rejected' && (
                  <button
                    onClick={() => {
                      onRejectProject(selectedProject.id);
                      onSelectProject(null);
                    }}
                    className="px-3 py-1.5 rounded-xl bg-rose-600/20 hover:bg-rose-600/35 border border-rose-500/40 text-rose-300 text-xs font-bold flex items-center gap-1.5 cursor-pointer"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                    Send to Reject Corner (Zed)
                  </button>
                )}
              </div>

              {selectedProject.video_path && !selectedProject.youtube_url && (
                <div className="mb-3 p-3 rounded-xl bg-[#181f33] border border-red-500/35 space-y-2.5">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 text-xs font-bold text-red-300">
                      <UploadCloud className="w-3.5 h-3.5" />
                      <span>Atlas · SEO & Audience Active-Time Publisher</span>
                    </div>
                    <button
                      type="button"
                      disabled={analyzingSeo}
                      onClick={handleAtlasAnalyze}
                      className="px-2.5 py-1 rounded-lg bg-red-600/20 hover:bg-red-600/35 border border-red-400/40 text-red-200 text-[10.5px] font-bold flex items-center gap-1 cursor-pointer disabled:opacity-50"
                    >
                      <Sparkles className="w-3 h-3" />
                      {analyzingSeo ? 'Analyzing SEO...' : 'Analyze SEO & Peak Time'}
                    </button>
                  </div>

                  {audienceInfo && (
                    <div
                      className={`p-2 rounded-lg border text-[11px] flex flex-col gap-0.5 ${
                        audienceInfo.is_audience_active_now
                          ? 'bg-emerald-950/40 border-emerald-500/35 text-emerald-200'
                          : 'bg-amber-950/35 border-amber-500/35 text-amber-200'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2 font-bold">
                        <span className="flex items-center gap-1">
                          <Clock className="w-3 h-3" />
                          {audienceInfo.is_audience_active_now
                            ? `Audience ACTIVE Now (${audienceInfo.current_local_time})`
                            : `Off-Peak Now (${audienceInfo.current_local_time}) · Peak @ ${audienceInfo.next_peak_local_label}`}
                        </span>
                        <span className="text-[10px] opacity-85">{audienceInfo.timezone}</span>
                      </div>
                      {audienceInfo.peak_windows?.length > 0 && (
                        <div className="text-[10px] opacity-90">
                          Peak Active Windows: {audienceInfo.peak_windows.join(' · ')} ({audienceInfo.analyzed_videos || 0} videos analyzed)
                        </div>
                      )}
                    </div>
                  )}

                  <div className="space-y-1.5">
                    <div>
                      <div className="flex items-center justify-between text-[10px] text-slate-400 mb-0.5">
                        <span>SEO Title (with #Shorts)</span>
                        <span className={seoTitle.length > 98 ? 'text-rose-400' : 'text-slate-400'}>
                          {seoTitle.length}/100
                        </span>
                      </div>
                      <input
                        type="text"
                        value={seoTitle}
                        onChange={(e) => setSeoTitle(e.target.value)}
                        placeholder="Atlas high-CTR Shorts title..."
                        className="w-full px-2.5 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-xs text-white focus:outline-none focus:border-red-400"
                      />
                    </div>
                    <div>
                      <div className="text-[10px] text-slate-400 mb-0.5">SEO Description & Hashtags</div>
                      <textarea
                        rows={2}
                        value={seoDesc}
                        onChange={(e) => setSeoDesc(e.target.value)}
                        placeholder="Click 'Analyze SEO & Peak Time' or type description..."
                        className="w-full px-2.5 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-[11px] text-slate-200 focus:outline-none focus:border-red-400 resize-none"
                      />
                    </div>
                    <div>
                      <div className="flex items-center gap-1 text-[10px] text-slate-400 mb-0.5">
                        <Tag className="w-3 h-3 text-red-300" />
                        <span>YouTube Tags (comma separated)</span>
                      </div>
                      <input
                        type="text"
                        value={seoTagsText}
                        onChange={(e) => setSeoTagsText(e.target.value)}
                        placeholder="minecraft, minecraft hindi, minecraft shorts..."
                        className="w-full px-2.5 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-[11px] text-slate-200 focus:outline-none focus:border-red-400"
                      />
                    </div>
                  </div>

                  {seoKeywords.length > 0 && (
                    <div className="flex flex-wrap gap-1">
                      {seoKeywords.map((kw, idx) => (
                        <span
                          key={idx}
                          className="px-2 py-0.5 rounded-full bg-slate-900 border border-slate-700 text-[10px] text-cyan-300"
                        >
                          {kw}
                        </span>
                      ))}
                    </div>
                  )}

                  {seoReasoning && <div className="text-[10.5px] text-slate-300 italic">{seoReasoning}</div>}

                  <div className="flex flex-wrap gap-2 pt-1">
                    <button
                      type="button"
                      disabled={publishingId === selectedProject.id}
                      onClick={() =>
                        onPublishYouTube(selectedProject.id, {
                          mode: 'auto',
                          title: seoTitle,
                          description: seoDesc,
                          tags: seoTagsText
                            .split(',')
                            .map((t) => t.trim())
                            .filter(Boolean),
                        })
                      }
                      className="px-3 py-1.5 rounded-xl bg-red-600 hover:bg-red-500 disabled:opacity-50 text-white text-xs font-bold flex items-center gap-1.5 cursor-pointer shadow"
                    >
                      <UploadCloud className="w-3.5 h-3.5" />
                      {publishingId === selectedProject.id
                        ? 'Atlas Uploading...'
                        : audienceInfo
                        ? audienceInfo.is_audience_active_now
                          ? 'Atlas Auto-Upload (Public Now)'
                          : `Atlas Auto-Upload (Schedule ${audienceInfo.next_peak_local_label})`
                        : 'Atlas Auto-Upload (Active Time)'}
                    </button>

                    <button
                      type="button"
                      disabled={publishingId === selectedProject.id}
                      onClick={() =>
                        onPublishYouTube(selectedProject.id, {
                          mode: 'public',
                          title: seoTitle,
                          description: seoDesc,
                          tags: seoTagsText
                            .split(',')
                            .map((t) => t.trim())
                            .filter(Boolean),
                        })
                      }
                      className="px-2.5 py-1.5 rounded-xl bg-emerald-600/25 hover:bg-emerald-600/40 border border-emerald-500/40 disabled:opacity-50 text-emerald-200 text-[11px] font-bold flex items-center gap-1 cursor-pointer"
                    >
                      Public Now
                    </button>

                    <button
                      type="button"
                      disabled={publishingId === selectedProject.id}
                      onClick={() =>
                        onPublishYouTube(selectedProject.id, {
                          mode: 'scheduled',
                          title: seoTitle,
                          description: seoDesc,
                          tags: seoTagsText
                            .split(',')
                            .map((t) => t.trim())
                            .filter(Boolean),
                          publish_at_iso: audienceInfo?.next_peak_utc_iso || null,
                        })
                      }
                      className="px-2.5 py-1.5 rounded-xl bg-amber-600/20 hover:bg-amber-600/35 border border-amber-500/40 disabled:opacity-50 text-amber-200 text-[11px] font-bold flex items-center gap-1 cursor-pointer"
                    >
                      <Calendar className="w-3 h-3" />
                      Schedule Peak
                    </button>
                  </div>
                </div>
              )}

              {selectedProject.video_path && (
                <div className="mb-3 p-3 rounded-xl bg-[#181f33] border border-purple-500/35 space-y-2">
                  <div className="flex items-center justify-between text-xs">
                    <span className="font-bold text-purple-300 flex items-center gap-1.5">
                      <Gauge className="w-3.5 h-3.5" />
                      Video Editor Speed Control (Final Upload File)
                    </span>
                    <span className="font-extrabold text-white">{editSpeed.toFixed(2)}x</span>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <input
                      type="range"
                      min="0.85"
                      max="1.50"
                      step="0.05"
                      value={editSpeed}
                      onChange={(e) => setEditSpeed(Number(e.target.value))}
                      className="flex-1 min-w-[120px] accent-purple-500"
                    />
                    <div className="flex gap-1">
                      {[0.9, 1.0, 1.15, 1.25, 1.4].map((s) => (
                        <button
                          key={s}
                          type="button"
                          onClick={() => setEditSpeed(s)}
                          className={`px-2 py-1 rounded text-[10px] font-bold cursor-pointer ${
                            Math.abs(editSpeed - s) < 0.02 ? 'bg-purple-500 text-white' : 'bg-slate-800 text-slate-300'
                          }`}
                        >
                          {s.toFixed(2).replace(/\.00$/, '.0')}x
                        </button>
                      ))}
                    </div>
                    <button
                      type="button"
                      disabled={applyingSpeed}
                      onClick={handleApplyFinalSpeed}
                      className="px-3 py-1.5 rounded-lg bg-purple-600 hover:bg-purple-500 disabled:opacity-50 text-white text-xs font-bold cursor-pointer"
                    >
                      {applyingSpeed ? 'Applying...' : 'Apply Speed to Final Video'}
                    </button>
                  </div>
                  {speedMsg && <div className="text-[11px] text-purple-200">{speedMsg}</div>}
                </div>
              )}

              {selectedProject.quality_notes && (
                <div className="p-2.5 rounded-xl bg-slate-900/70 border border-slate-800 text-xs text-slate-300 mb-3">
                  <span className="font-bold text-amber-400">Director Omar:</span> {selectedProject.quality_notes}
                </div>
              )}

              <div className="text-xs font-bold text-slate-300 mb-2">
                Matched Script Beats & Image Overlays ({selectedProject.matched_beats?.length || 0})
              </div>
              <div className="space-y-2 overflow-y-auto pr-1">
                {(selectedProject.matched_beats || []).map((b, i) => (
                  <div
                    key={i}
                    className="flex items-center gap-3 p-2 rounded-xl bg-[#1a2235] border border-slate-800/90"
                  >
                    {b.image_id ? (
                      <img
                        src={`/api/media/image/${b.image_id}`}
                        alt=""
                        className="w-12 h-12 rounded-lg object-cover shrink-0 border border-slate-700"
                      />
                    ) : (
                      <div className="w-12 h-12 rounded-lg bg-slate-800 shrink-0" />
                    )}
                    <div className="flex-1 min-w-0">
                      <div className="flex items-center gap-1.5 text-[11px] font-bold text-white">
                        <span>{b.emoji}</span>
                        <span className="truncate">{b.caption_text}</span>
                      </div>
                      <div className="text-[10.5px] text-slate-400 truncate">{b.spoken_text}</div>
                      <div className="text-[10px] text-amber-300/90 mt-0.5">
                        {b.start_sec?.toFixed(2)}s → {b.end_sec?.toFixed(2)}s · Emotion: {b.emotion} · File: {b.image_name}
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      )}
    </>
  );
};
