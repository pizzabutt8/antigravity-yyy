import React from 'react';
import { AgentState, ProjectItem } from '../types';

interface WorkerCardsProps {
  agents: AgentState[];
  projects: ProjectItem[];
}

const STAGES = ['Read script', 'Scout imgs', 'Voice', 'Images', 'Edit', 'Polish', 'Director'];

export const WorkerCards: React.FC<WorkerCardsProps> = ({ agents, projects }) => {
  const workers = ['Mika', 'Rio'];

  return (
    <aside className="w-72 shrink-0 flex flex-col gap-3">
      {workers.map((name) => {
        const agent = agents.find((a) => a.name === name);
        const activeProj = projects.find(
          (p) =>
            p.assigned_worker === name &&
            !['gallery', 'published', 'rejected'].includes(p.status)
        );

        const stageIdx = activeProj
          ? Math.max(0, STAGES.indexOf(activeProj.current_stage))
          : -1;
        const beats = activeProj?.matched_beats || [];

        return (
          <div
            key={name}
            className="rounded-2xl bg-[#151b2b] border border-slate-800 p-3.5 shadow-lg flex flex-col gap-2.5"
          >
            <div className="flex items-center justify-between">
              <span className="text-xs font-extrabold text-amber-400">{name}</span>
              <span
                className={`text-[10px] px-2 py-0.5 rounded-full font-semibold ${
                  activeProj
                    ? 'bg-orange-500/20 text-orange-300'
                    : 'bg-slate-800 text-slate-400'
                }`}
              >
                {activeProj ? `${activeProj.stage_progress}%` : agent?.badge_text || 'free'}
              </span>
            </div>

            <div className="text-sm font-bold text-white leading-tight truncate">
              {activeProj ? activeProj.title : 'Waiting for an approved script'}
            </div>

            {/* 5-Stage Pipeline Pills matching the video */}
            <div className="flex flex-wrap gap-1">
              {STAGES.map((st, idx) => {
                const done = activeProj && idx < stageIdx;
                const current = activeProj && idx === stageIdx;
                return (
                  <span
                    key={st}
                    className={`px-2 py-0.5 rounded-full text-[9.5px] font-bold transition-colors ${
                      done
                        ? 'bg-emerald-500/20 text-emerald-300 ring-1 ring-emerald-500/40'
                        : current
                        ? 'bg-orange-500 text-slate-950 animate-pulse'
                        : 'bg-slate-800/90 text-slate-500'
                    }`}
                  >
                    {st}
                  </span>
                );
              })}
            </div>

            <div className="text-[11px] text-slate-400 min-h-[16px] truncate">
              {activeProj ? activeProj.stage_detail : agent?.status_text || 'Idle'}
            </div>

            {/* 5 Live Matched Image Scene Slots */}
            <div className="grid grid-cols-5 gap-1.5 pt-1">
              {[0, 1, 2, 3, 4].map((slot) => {
                const beat = beats[slot];
                return (
                  <div
                    key={slot}
                    className="aspect-[9/14] rounded-lg bg-[#0d111a] border border-slate-800 overflow-hidden relative flex items-center justify-center"
                    title={beat ? `${beat.emoji} ${beat.caption_text}` : 'Pending beat slot'}
                  >
                    {beat?.image_id ? (
                      <>
                        <img
                          src={`/api/media/image/${beat.image_id}`}
                          alt={beat.image_name || ''}
                          className="w-full h-full object-cover"
                        />
                        <span className="absolute bottom-0.5 right-0.5 text-[11px] drop-shadow">
                          {beat.emoji}
                        </span>
                      </>
                    ) : (
                      <div className="w-2 h-2 rounded-full bg-slate-800" />
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        );
      })}
    </aside>
  );
};
