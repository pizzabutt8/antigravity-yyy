import React, { useEffect, useState } from 'react';
import { api } from './api';
import { BottomGallery } from './components/BottomGallery';
import { ChannelIntelView } from './components/ChannelIntelView';
import { ConnectorsView } from './components/ConnectorsView';
import { GameplayView } from './components/GameplayView';
import { ImagePackView } from './components/ImagePackView';
import { LeftSidebar } from './components/LeftSidebar';
import { ScheduleView } from './components/ScheduleView';
import { ActiveTab, TopNav } from './components/TopNav';
import { VideoReviewView } from './components/VideoReviewView';
import { VidIQView } from './components/VidIQView';
import { VirtualOffice } from './components/VirtualOffice';
import { WorkerCards } from './components/WorkerCards';
import { CloudDashboard } from './CloudDashboard';
import { ProjectItem, StudioState } from './types';

export function App() {
  const [state, setState] = useState<StudioState | null>(null);
  const [cloudMode, setCloudMode] = useState(false);
  const [activeTab, setActiveTab] = useState<ActiveTab>('studio');
  const [galleryTab, setGalleryTab] = useState<'gallery' | 'in_progress' | 'rejected'>('gallery');
  const [selectedProject, setSelectedProject] = useState<ProjectItem | null>(null);
  const [runningPipeline, setRunningPipeline] = useState(false);
  const [publishingId, setPublishingId] = useState<string | null>(null);
  const [bannerError, setBannerError] = useState('');

  const refreshState = async () => {
    const s = await api.getState();
    setState(s);
    setCloudMode(false);
  };

  useEffect(() => {
    let es: EventSource | null = null;
    refreshState()
      .then(() => {
        es = new EventSource('/api/events');
        es.onmessage = (ev) => {
          try {
            const next: StudioState = JSON.parse(ev.data);
            setState(next);
            setSelectedProject((prev) =>
              prev ? next.projects.find((p) => p.id === prev.id) || prev : null
            );
          } catch {
            // ignore parse glitch
          }
        };
      })
      .catch(() => {
        // When deployed on Cloudflare Pages (Worker-only control plane), fall back to CloudDashboard
        setCloudMode(true);
      });
    return () => {
      if (es) es.close();
    };
  }, []);

  const handleRunPipeline = async (customTopic = '') => {
    setBannerError('');
    setRunningPipeline(true);
    try {
      await api.runPipeline(state?.settings.selected_category, customTopic, false);
      setGalleryTab('in_progress');
    } catch (err: any) {
      setBannerError(err.message);
    } finally {
      setRunningPipeline(false);
    }
  };

  const handleCancelAll = async () => {
    setBannerError('');
    try {
      await api.cancelAllTasks();
      await refreshState();
    } catch (err: any) {
      setBannerError(err.message);
    }
  };

  const handleToggleAutoMode = async () => {
    setBannerError('');
    try {
      const next = !Boolean(state?.settings.auto_continuous_mode);
      await api.toggleAutoMode(next);
      if (next) setGalleryTab('in_progress');
      await refreshState();
    } catch (err: any) {
      setBannerError(err.message);
    }
  };

  const handlePublish = async (
    id: string,
    opts?: {
      mode?: 'auto' | 'public' | 'scheduled';
      privacy_status?: string;
      publish_at_iso?: string | null;
      title?: string;
      description?: string;
      tags?: string[];
    }
  ) => {
    setPublishingId(id);
    setBannerError('');
    try {
      await api.publishProject(id, opts || { mode: 'auto' });
      await refreshState();
    } catch (err: any) {
      setBannerError(err.message);
    } finally {
      setPublishingId(null);
    }
  };

  if (cloudMode) {
    return <CloudDashboard />;
  }

  if (!state) {
    return (
      <div className="min-h-screen bg-[#0d111a] flex items-center justify-center text-sm text-slate-400">
        Loading Auto-Shorts AI Studio...
      </div>
    );
  }

  const galleryCount = state.projects.filter(
    (p) => p.status === 'gallery' || p.status === 'published'
  ).length;

  return (
    <div className="min-h-screen bg-[#0d111a] text-slate-100 flex flex-col">
      <TopNav
        activeTab={activeTab}
        onTabChange={setActiveTab}
        modelSummary={state.model_summary}
        imageCount={state.pack_summary.total_images}
        gameplayCount={state.gameplay_count}
        galleryCount={galleryCount}
        scheduleEnabled={Boolean(state.schedule.enabled)}
      />

      {bannerError && (
        <div className="mx-4 mt-3 px-4 py-2.5 rounded-xl bg-rose-500/15 border border-rose-500/40 text-xs text-rose-200 flex items-center justify-between">
          <span>{bannerError}</span>
          <button onClick={() => setBannerError('')} className="underline ml-4 cursor-pointer">
            Dismiss
          </button>
        </div>
      )}

      {activeTab === 'studio' && (
        <main className="flex-1 p-3.5 flex flex-col overflow-hidden">
          <div className="flex-1 flex flex-col lg:flex-row gap-3.5 min-h-0">
            <LeftSidebar
              agents={state.agents}
              projects={state.projects}
              settings={state.settings}
              voiceConfig={state.voice_config}
              galleryTab={galleryTab}
              onGalleryTabChange={setGalleryTab}
              onSelectCategory={async (cat) => {
                await api.updateSettings({ selected_category: cat });
                await refreshState();
              }}
              onUpdateVoice={async (updates) => {
                await api.updateSettings(updates);
                await refreshState();
              }}
              onRunPipeline={handleRunPipeline}
              onCancelAll={handleCancelAll}
              onToggleAutoMode={handleToggleAutoMode}
              onApprove={async (id) => {
                await api.approveProject(id);
                await refreshState();
              }}
              onReject={async (id) => {
                await api.rejectProject(id, 'Rejected by Admin');
                await refreshState();
              }}
              onToggleManualGate={async () => {
                await api.updateSettings({
                  manual_approval_gate: !state.settings.manual_approval_gate,
                });
                await refreshState();
              }}
              running={runningPipeline}
            />

            <div className="flex-1 flex flex-col min-w-0">
              <VirtualOffice
                agents={state.agents}
                projects={state.projects}
                onSelectProject={setSelectedProject}
              />
            </div>

            <WorkerCards agents={state.agents} projects={state.projects} />
          </div>

          <BottomGallery
            logs={state.logs}
            projects={state.projects}
            galleryTab={galleryTab}
            selectedProject={selectedProject}
            onSelectProject={setSelectedProject}
            onPublishYouTube={handlePublish}
            onRejectProject={async (id) => {
              await api.rejectProject(id, 'Rejected from Gallery');
              await refreshState();
            }}
            publishingId={publishingId}
          />
        </main>
      )}

      {activeTab === 'review' && <VideoReviewView />}
      {activeTab === 'gallery' && (
        <div className="p-5 max-w-7xl mx-auto w-full">
          <div className="flex items-center justify-between mb-4">
            <h2 className="text-xl font-extrabold text-white">Studio Video Gallery</h2>
            <div className="flex gap-1.5 bg-[#151b2b] p-1 rounded-xl border border-slate-800">
              {(['gallery', 'in_progress', 'rejected'] as const).map((t) => (
                <button
                  key={t}
                  onClick={() => setGalleryTab(t)}
                  className={`px-3 py-1 rounded-lg text-xs font-bold cursor-pointer ${
                    galleryTab === t ? 'bg-slate-800 text-white' : 'text-slate-400'
                  }`}
                >
                  {t.replace('_', ' ')}
                </button>
              ))}
            </div>
          </div>
          <BottomGallery
            logs={state.logs}
            projects={state.projects}
            galleryTab={galleryTab}
            selectedProject={selectedProject}
            onSelectProject={setSelectedProject}
            onPublishYouTube={handlePublish}
            onRejectProject={async (id) => {
              await api.rejectProject(id, 'Rejected from Gallery');
              await refreshState();
            }}
            publishingId={publishingId}
          />
        </div>
      )}

      {activeTab === 'images' && <ImagePackView />}
      {activeTab === 'gameplay' && <GameplayView />}
      {activeTab === 'channels' && (
        <ChannelIntelView
          onCreateFromTopic={(topicTitle) => {
            setActiveTab('studio');
            handleRunPipeline(topicTitle);
          }}
        />
      )}
      {activeTab === 'vidiq' && (
        <VidIQView
          onCreateFromTopic={(topicTitle) => {
            setActiveTab('studio');
            handleRunPipeline(topicTitle);
          }}
          onGoToConnectors={() => setActiveTab('connectors')}
        />
      )}
      {activeTab === 'connectors' && <ConnectorsView />}
      {activeTab === 'schedule' && (
        <ScheduleView settings={state.settings} onSettingsUpdated={refreshState} />
      )}
    </div>
  );
}

export default App;
