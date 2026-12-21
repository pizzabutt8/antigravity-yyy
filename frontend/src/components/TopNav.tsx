import React from 'react';
import {
  BarChart3,
  Cable,
  CalendarClock,
  Film,
  Gamepad2,
  Images,
  Sparkles,
  TrendingUp,
} from 'lucide-react';

export type ActiveTab =
  | 'studio'
  | 'review'
  | 'gallery'
  | 'images'
  | 'gameplay'
  | 'channels'
  | 'vidiq'
  | 'connectors'
  | 'schedule';

interface TopNavProps {
  activeTab: ActiveTab;
  onTabChange: (tab: ActiveTab) => void;
  modelSummary: string;
  imageCount: number;
  gameplayCount: number;
  galleryCount: number;
  scheduleEnabled: boolean;
}

export const TopNav: React.FC<TopNavProps> = ({
  activeTab,
  onTabChange,
  modelSummary,
  imageCount,
  gameplayCount,
  galleryCount,
  scheduleEnabled,
}) => {
  const tabs: Array<{ id: ActiveTab; label: string; icon: React.ReactNode; badge?: string | number }> = [
    { id: 'studio', label: 'Studio', icon: <Sparkles className="w-3.5 h-3.5" /> },
    { id: 'review', label: 'Review', icon: <Film className="w-3.5 h-3.5" /> },
    { id: 'gallery', label: 'Gallery', icon: <Film className="w-3.5 h-3.5" />, badge: galleryCount },
    { id: 'images', label: 'Image Pack', icon: <Images className="w-3.5 h-3.5" />, badge: imageCount },
    { id: 'gameplay', label: 'Parkour BG', icon: <Gamepad2 className="w-3.5 h-3.5" />, badge: gameplayCount },
    { id: 'channels', label: 'Channel Intel', icon: <TrendingUp className="w-3.5 h-3.5" /> },
    { id: 'vidiq', label: 'VidIQ Growth', icon: <BarChart3 className="w-3.5 h-3.5" />, badge: '0 CR' },
    { id: 'connectors', label: 'Connectors', icon: <Cable className="w-3.5 h-3.5" /> },
    {
      id: 'schedule',
      label: 'Daily Auto',
      icon: <CalendarClock className="w-3.5 h-3.5" />,
      badge: scheduleEnabled ? 'ON' : undefined,
    },
  ];

  const isConnected = modelSummary !== 'Setup Connectors';

  return (
    <header className="h-14 px-4 bg-[#101521] border-b border-slate-800/80 flex items-center justify-between gap-4 shrink-0">
      <div className="flex items-center gap-3 overflow-x-auto no-scrollbar">
        <div className="flex items-center gap-2 pr-2 border-r border-slate-800 shrink-0">
          <div className="w-7 h-7 rounded-lg bg-gradient-to-br from-amber-400 to-orange-600 flex items-center justify-center text-slate-950 font-black text-xs shadow">
            AS
          </div>
          <span className="font-bold text-sm tracking-tight text-white hidden sm:inline">
            Auto-Shorts Studio
          </span>
        </div>

        <nav className="flex items-center gap-1.5">
          {tabs.map((t) => {
            const active = activeTab === t.id;
            return (
              <button
                key={t.id}
                onClick={() => onTabChange(t.id)}
                className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition-all whitespace-nowrap cursor-pointer ${
                  active
                    ? 'bg-slate-800 text-white shadow-sm ring-1 ring-slate-700'
                    : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800/50'
                }`}
              >
                {t.icon}
                <span>{t.label}</span>
                {t.badge !== undefined && (
                  <span
                    className={`ml-0.5 px-1.5 py-0.2 rounded-full text-[10px] font-semibold ${
                      t.badge === 'ON'
                        ? 'bg-emerald-500/20 text-emerald-300'
                        : 'bg-slate-700/80 text-slate-300'
                    }`}
                  >
                    {t.badge}
                  </span>
                )}
              </button>
            );
          })}
        </nav>
      </div>

      <button
        onClick={() => onTabChange('connectors')}
        title="Click to configure AI, ElevenLabs, YouTube & Custom Connectors"
        className="flex flex-col items-end px-3 py-1 rounded-xl bg-[#161d2e] hover:bg-[#1c253b] border border-slate-700/70 transition-colors shrink-0 cursor-pointer"
      >
        <div className="flex items-center gap-1.5 text-[11px] font-semibold text-slate-200">
          <span
            className={`w-2 h-2 rounded-full ${
              isConnected ? 'bg-emerald-400 animate-pulse' : 'bg-amber-400'
            }`}
          />
          <span>{isConnected ? 'Active Stack' : 'Connectors'}</span>
        </div>
        <div className="text-[10px] text-slate-400 max-w-[230px] truncate">{modelSummary}</div>
      </button>
    </header>
  );
};
