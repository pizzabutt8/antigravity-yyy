import React from 'react';
import { AgentState, ProjectItem } from '../types';

interface VirtualOfficeProps {
  agents: AgentState[];
  projects: ProjectItem[];
  onSelectProject: (proj: ProjectItem) => void;
}

const ZONE_COORDS: Record<string, { x: number; y: number }> = {
  research_nova: { x: 118, y: 124 },
  research_echo: { x: 64, y: 196 },
  approver: { x: 268, y: 118 },
  strategist: { x: 430, y: 126 },
  production_mika: { x: 586, y: 142 },
  production_rio: { x: 710, y: 196 },
  reject: { x: 116, y: 330 },
  director: { x: 204, y: 318 },
  editor: { x: 414, y: 325 },
  scout: { x: 568, y: 325 },
  publisher: { x: 714, y: 322 },
  hr: { x: 430, y: 238 },
};

function getAgentPosition(agent: AgentState): { x: number; y: number } {
  const tz = agent.target_zone || agent.zone;
  if (agent.name === 'Mira') {
    if (tz === 'research') return { x: 118, y: 168 };
    if (tz === 'approver') return { x: 268, y: 155 };
    if (tz === 'strategist') return { x: 430, y: 152 };
    if (tz === 'production') return { x: 632, y: 176 };
    if (tz === 'publisher') return { x: 714, y: 294 };
    if (tz === 'scout') return { x: 568, y: 294 };
    if (tz === 'editor') return { x: 414, y: 294 };
    if (tz === 'director') return { x: 204, y: 292 };
    if (tz === 'reject') return { x: 116, y: 294 };
    return ZONE_COORDS.hr;
  }
  if (agent.name === 'Mika') {
    if (tz === 'approver') return { x: 325, y: 145 };
    if (tz === 'editor') return { x: 394, y: 292 };
    if (tz === 'director') return { x: 248, y: 300 };
    return ZONE_COORDS.production_mika;
  }
  if (agent.name === 'Rio') {
    if (tz === 'approver') return { x: 332, y: 170 };
    if (tz === 'editor') return { x: 434, y: 292 };
    if (tz === 'director') return { x: 256, y: 332 };
    return ZONE_COORDS.production_rio;
  }
  if (agent.name === 'Vex') {
    if (tz === 'director') return { x: 262, y: 325 };
    return ZONE_COORDS.editor;
  }
  if (agent.name === 'Atlas') {
    if (tz === 'director') return { x: 265, y: 324 };
    return ZONE_COORDS.publisher;
  }
  if (agent.name === 'Kairo') {
    if (tz === 'research') return { x: 185, y: 162 };
    return ZONE_COORDS.strategist;
  }
  if (agent.name === 'Nova') return ZONE_COORDS.research_nova;
  if (agent.name === 'Echo') return ZONE_COORDS.research_echo;
  if (agent.name === 'Max') return ZONE_COORDS.approver;
  if (agent.name === 'Pixel') return ZONE_COORDS.scout;
  if (agent.name === 'Omar') return ZONE_COORDS.director;
  if (agent.name === 'Zed') return ZONE_COORDS.reject;
  return { x: 360, y: 210 };
}

interface CharacterAvatarProps {
  agent: AgentState;
}

const CharacterAvatar: React.FC<CharacterAvatarProps> = ({ agent }) => {
  const pos = getAgentPosition(agent);
  const name = agent.name;

  // Distinct character appearance matching the reference video
  const skin = name === 'Zed' ? '#a3c977' : '#fcd5b5';
  const shirt =
    name === 'Nova'
      ? '#b91c1c'
      : name === 'Echo'
      ? '#16a34a'
      : name === 'Max'
      ? '#64748b'
      : name === 'Pixel'
      ? '#0d9488'
      : name === 'Kairo'
      ? '#0284c7'
      : name === 'Mira'
      ? '#e11d48'
      : name === 'Vex'
      ? '#9333ea'
      : name === 'Mika'
      ? '#f97316'
      : name === 'Rio'
      ? '#22c55e'
      : name === 'Omar'
      ? '#1d4ed8'
      : name === 'Atlas'
      ? '#dc2626'
      : '#6b7280';

  const pillColor =
    name === 'Mika'
      ? 'bg-orange-500 text-white'
      : name === 'Rio'
      ? 'bg-amber-500 text-slate-950'
      : name === 'Pixel'
      ? 'bg-teal-500 text-slate-950'
      : name === 'Kairo'
      ? 'bg-sky-500 text-slate-950'
      : name === 'Mira'
      ? 'bg-rose-600 text-white border border-rose-300/70'
      : name === 'Vex'
      ? 'bg-fuchsia-600 text-white'
      : name === 'Omar'
      ? 'bg-slate-900/95 text-amber-300 border border-amber-400/50'
      : name === 'Atlas'
      ? 'bg-red-600 text-white border border-red-300/70'
      : name === 'Max'
      ? 'bg-violet-600 text-white'
      : name === 'Zed'
      ? 'bg-emerald-900 text-emerald-200 border border-emerald-500/40'
      : 'bg-slate-900/95 text-cyan-300 border border-cyan-500/40';

  const isBusy =
    agent.progress > 0 &&
    agent.progress < 100 &&
    !agent.status_text.toLowerCase().includes('waiting');

  return (
    <g
      style={{
        transform: `translate(${pos.x}px, ${pos.y}px)`,
        transition: 'transform 0.85s cubic-bezier(0.22, 1, 0.36, 1)',
      }}
    >
      {/* Overhead status pill */}
      <foreignObject x={-85} y={-88} width={170} height={46}>
        <div className="flex flex-col items-center justify-end h-full pointer-events-none">
          <div
            className={`px-2 py-0.5 rounded-full text-[9.5px] font-bold shadow-lg truncate max-w-[164px] flex items-center gap-1 ${pillColor}`}
          >
            <span>{name}</span>
            {agent.badge_text && agent.badge_text !== 'free' && (
              <span className="opacity-90 font-semibold">· {agent.badge_text}</span>
            )}
          </div>
          {isBusy && (
            <div className="mt-0.5 px-1.5 py-[1px] rounded bg-black/75 text-[8px] text-slate-200 truncate max-w-[155px]">
              {agent.status_text}
            </div>
          )}
        </div>
      </foreignObject>

      {/* Drop shadow */}
      <ellipse cx={0} cy={38} rx={16} ry={5} fill="rgba(0,0,0,0.45)" />

      {/* Legs */}
      <rect x={-9} y={20} width={6} height={16} rx={2} fill="#1e293b" />
      <rect x={3} y={20} width={6} height={16} rx={2} fill="#1e293b" />

      {/* Torso */}
      <rect x={-14} y={-2} width={28} height={24} rx={6} fill={shirt} />
      {name === 'Mika' && (
        <>
          <rect x={-9} y={-2} width={4} height={24} fill="#fde047" opacity={0.85} />
          <rect x={5} y={-2} width={4} height={24} fill="#fde047" opacity={0.85} />
        </>
      )}
      {name === 'Omar' && <polygon points="0,-1 -3,12 0,18 3,12" fill="#ef4444" />}

      {/* Arms */}
      <rect x={-20} y={0} width={6} height={18} rx={3} fill={skin} />
      <rect x={14} y={0} width={6} height={18} rx={3} fill={skin} />

      {/* Carrying item animation */}
      {agent.carrying === 'script' && (
        <g transform="translate(18, 2)">
          <rect x={0} y={0} width={14} height={18} rx={2} fill="#ef4444" stroke="#fecaca" strokeWidth={1} />
          <line x1={3} y1={5} x2={11} y2={5} stroke="#fff" strokeWidth={1.5} />
          <line x1={3} y1={9} x2={11} y2={9} stroke="#fff" strokeWidth={1.5} />
        </g>
      )}
      {agent.carrying === 'video' && (
        <g transform="translate(18, -4)">
          <rect x={0} y={0} width={18} height={24} rx={3} fill="#7c3aed" stroke="#ddd6fe" strokeWidth={1.2} />
          <polygon points="7,8 7,16 14,12" fill="#fff" />
        </g>
      )}

      {/* Head */}
      <circle cx={0} cy={-18} r={16} fill={skin} stroke="#1e293b" strokeWidth={1.5} />

      {/* Hair / Hat / Glasses */}
      {name === 'Mika' && (
        <g>
          <path d="M -17 -20 Q 0 -38 17 -20 Z" fill="#f59e0b" stroke="#92400e" strokeWidth={1} />
          <rect x={-19} y={-21} width={38} height={4} rx={2} fill="#fbbf24" />
        </g>
      )}
      {name === 'Max' && (
        <>
          <path d="M -15 -22 Q 0 -34 15 -22" fill="#cbd5e1" />
          <path d="M -11 -8 Q 0 2 11 -8 L 8 -2 Q 0 4 -8 -2 Z" fill="#cbd5e1" />
          <circle cx={-5.5} cy={-18} r={4.5} fill="none" stroke="#334155" strokeWidth={1.4} />
          <circle cx={5.5} cy={-18} r={4.5} fill="none" stroke="#334155" strokeWidth={1.4} />
        </>
      )}
      {name === 'Omar' && <path d="M -15 -22 Q 0 -35 15 -22 L 15 -26 Q 0 -36 -15 -26 Z" fill="#1e293b" />}
      {name === 'Pixel' && (
        <g>
          <path d="M -15 -21 Q 0 -36 15 -21 Z" fill="#14b8a6" />
          <rect x={-16} y={-22} width={32} height={4} rx={2} fill="#2dd4bf" />
          <rect x={-11} y={-20} width={22} height={6} rx={3} fill="#0f172a" stroke="#5eead4" strokeWidth={1} />
        </g>
      )}
      {name === 'Kairo' && (
        <g>
          <path d="M -15 -22 Q 0 -35 15 -22 Z" fill="#0f172a" />
          <rect x={-10} y={-20} width={20} height={5} rx={2} fill="#38bdf8" opacity={0.85} />
        </g>
      )}
      {name === 'Mira' && (
        <g>
          <path d="M -17 -19 Q 0 -37 17 -19 L 17 -8 Q 14 -14 12 -18 Q 0 -24 -12 -18 Q -14 -14 -17 -8 Z" fill="#881337" />
          <circle cx={-5.5} cy={-18} r={4.5} fill="none" stroke="#fda4af" strokeWidth={1.3} />
          <circle cx={5.5} cy={-18} r={4.5} fill="none" stroke="#fda4af" strokeWidth={1.3} />
          <line x1={-1} y1={-18} x2={1} y2={-18} stroke="#fda4af" strokeWidth={1.2} />
        </g>
      )}
      {name === 'Vex' && (
        <g>
          <path d="M -15 -22 Q 0 -35 15 -22 Z" fill="#a855f7" />
          <rect x={-18} y={-22} width={5} height={11} rx={2} fill="#ec4899" />
          <rect x={13} y={-22} width={5} height={11} rx={2} fill="#ec4899" />
          <path d="M -16 -22 Q 0 -37 16 -22" fill="none" stroke="#f472b6" strokeWidth={2} />
        </g>
      )}
      {name === 'Rio' && <path d="M -15 -21 Q 0 -35 15 -21 Z" fill="#1e293b" />}
      {name === 'Atlas' && (
        <g>
          <path d="M -16 -21 Q 0 -37 16 -21 Z" fill="#dc2626" stroke="#7f1d1d" strokeWidth={1} />
          <rect x={-18} y={-22} width={36} height={4} rx={2} fill="#ef4444" />
          <polygon points="-2,-31 -2,-24 5,-27.5" fill="#ffffff" />
        </g>
      )}
      {name === 'Zed' && (
        <>
          <line x1={-8} y1={-28} x2={-2} y2={-24} stroke="#14532d" strokeWidth={1.5} />
          <line x1={-7} y1={-24} x2={-3} y2={-28} stroke="#14532d" strokeWidth={1.5} />
          <circle cx={-5} cy={-18} r={2.2} fill="#14532d" />
          <circle cx={5} cy={-18} r={2.2} fill="#14532d" />
          <path d="M -6 -10 Q 0 -13 6 -10" fill="none" stroke="#14532d" strokeWidth={1.6} />
        </>
      )}
      {name !== 'Zed' && (
        <>
          <circle cx={-5.5} cy={-18} r={2} fill="#0f172a" />
          <circle cx={5.5} cy={-18} r={2} fill="#0f172a" />
          <path d="M -4 -10 Q 0 -7 4 -10" fill="none" stroke="#7c2d12" strokeWidth={1.5} strokeLinecap="round" />
        </>
      )}
    </g>
  );
};

export const VirtualOffice: React.FC<VirtualOfficeProps> = ({ agents, projects, onSelectProject }) => {
  const approvedCount = projects.filter((p) => p.status === 'approved').length;
  const galleryCount = projects.filter((p) => p.status === 'gallery' || p.status === 'published').length;
  const rejectedCount = projects.filter((p) => p.status === 'rejected').length;
  const pendingCount = projects.filter((p) => p.status === 'script_pending' || p.status === 'researching').length;

  const omarWatching = projects.find((p) => p.status === 'director_review') || projects.find((p) => p.status === 'gallery');
  const omarAgent = agents.find((a) => a.name === 'Omar');
  const isOmarBusy = omarAgent && omarAgent.status_text.toLowerCase().includes('watching');

  return (
    <div className="relative w-full h-full min-h-[380px] rounded-2xl bg-[#1b2234] border border-slate-800/90 overflow-hidden shadow-2xl select-none">
      {/* Subtle grid floor background */}
      <svg viewBox="0 0 800 420" className="w-full h-full" preserveAspectRatio="xMidYMid meet">
        <defs>
          <linearGradient id="floorGrad" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#1e293b" />
            <stop offset="100%" stopColor="#141c2e" />
          </linearGradient>
          <pattern id="grid" width="32" height="32" patternUnits="userSpaceOnUse">
            <path d="M 32 0 L 0 0 0 32" fill="none" stroke="rgba(148,163,184,0.06)" strokeWidth="1" />
          </pattern>
        </defs>

        {/* Office Wall & Floor */}
        <rect x="0" y="0" width="800" height="82" fill="#232c43" />
        <rect x="0" y="82" width="800" height="338" fill="url(#floorGrad)" />
        <rect x="0" y="82" width="800" height="338" fill="url(#grid)" />

        {/* Wall analytics windows & clock */}
        {[35, 225, 515, 675].map((wx, idx) => (
          <g key={idx} transform={`translate(${wx}, 16)`}>
            <rect width="74" height="50" rx="4" fill="#17253a" stroke="#334155" strokeWidth="1.5" />
            <rect x="8" y="28" width="9" height="16" fill="#38bdf8" opacity="0.5" />
            <rect x="21" y="20" width="9" height="24" fill="#38bdf8" opacity="0.7" />
            <rect x="34" y="12" width="9" height="32" fill="#38bdf8" opacity="0.85" />
            <rect x="47" y="22" width="9" height="22" fill="#38bdf8" opacity="0.6" />
          </g>
        ))}

        {/* Wall clock */}
        <g transform="translate(465, 38)">
          <circle r="16" fill="#f8fafc" stroke="#334155" strokeWidth="3" />
          <line x1="0" y1="0" x2="0" y2="-9" stroke="#0f172a" strokeWidth="2" strokeLinecap="round" />
          <line x1="0" y1="0" x2="7" y2="3" stroke="#ef4444" strokeWidth="1.5" strokeLinecap="round" />
        </g>

        {/* Potted trees */}
        {[205, 488, 765].map((tx, idx) => (
          <g key={idx} transform={`translate(${tx}, 90)`}>
            <rect x="-8" y="8" width="16" height="14" rx="2" fill="#9a3412" />
            <circle cx="-6" cy="-2" r="10" fill="#16a34a" />
            <circle cx="6" cy="-2" r="10" fill="#15803d" />
            <circle cx="0" cy="-10" r="11" fill="#22c55e" />
          </g>
        ))}

        {/* ZONE 1: RESEARCH (Cyan) */}
        <g>
          <polygon
            points="16,95 184,95 184,248 16,248"
            fill="rgba(6, 182, 212, 0.08)"
            stroke="#22d3ee"
            strokeWidth="2.2"
          />
          <text x="24" y="238" fill="#22d3ee" fontSize="10.5" fontWeight="800" letterSpacing="1.1">
            RESEARCH
          </text>
          <rect x="86" y="135" width="60" height="22" rx="4" fill="#78350f" stroke="#b45309" strokeWidth="1.5" />
          <rect x="42" y="200" width="60" height="22" rx="4" fill="#78350f" stroke="#b45309" strokeWidth="1.5" />
          <rect x="116" y="120" width="22" height="16" rx="2" fill="#0f172a" stroke="#38bdf8" strokeWidth="1" />
          <rect x="74" y="185" width="22" height="16" rx="2" fill="#0f172a" stroke="#38bdf8" strokeWidth="1" />
        </g>

        {/* ZONE 2: APPROVER MAX (Violet) */}
        <g>
          <polygon
            points="196,88 340,88 340,210 196,210"
            fill="rgba(139, 92, 246, 0.09)"
            stroke="#a78bfa"
            strokeWidth="2"
          />
          <rect x="230" y="126" width="76" height="22" rx="4" fill="#78350f" stroke="#b45309" strokeWidth="1.5" />
          <g transform="translate(202, 160)">
            <rect width="58" height="20" rx="6" fill="#312e81" stroke="#6366f1" />
            <text x="29" y="14" textAnchor="middle" fill="#c7d2fe" fontSize="9" fontWeight="800">
              NEW {pendingCount}
            </text>
          </g>
          <g transform="translate(266, 160)">
            <rect width="68" height="20" rx="6" fill="#064e3b" stroke="#10b981" />
            <text x="34" y="14" textAnchor="middle" fill="#a7f3d0" fontSize="9" fontWeight="800">
              SAVED {approvedCount + galleryCount}
            </text>
          </g>
        </g>

        {/* ZONE 2B: CHANNEL COACH KAIRO (Sky / YT Analytics) */}
        <g>
          <polygon
            points="352,90 508,90 508,198 352,198"
            fill="rgba(14, 165, 233, 0.09)"
            stroke="#38bdf8"
            strokeWidth="2.2"
          />
          <text x="362" y="190" fill="#38bdf8" fontSize="9.5" fontWeight="800" letterSpacing="1">
            COACH · KAIRO (YT)
          </text>
          <rect x="386" y="138" width="88" height="20" rx="4" fill="#78350f" stroke="#b45309" strokeWidth="1.5" />
          <rect x="392" y="119" width="36" height="19" rx="2" fill="#0f172a" stroke="#ef4444" strokeWidth="1.1" />
          <rect x="434" y="119" width="32" height="19" rx="2" fill="#0f172a" stroke="#38bdf8" strokeWidth="1.1" />
        </g>

        {/* ZONE 3: PRODUCTION FLOOR (Orange) */}
        <g>
          <polygon
            points="520,95 784,95 784,256 520,256"
            fill="rgba(249, 115, 22, 0.08)"
            stroke="#fb923c"
            strokeWidth="2.2"
          />
          <text x="532" y="246" fill="#fb923c" fontSize="10" fontWeight="800" letterSpacing="1">
            PRODUCTION · PARKOUR & IMAGES
          </text>
          <rect x="550" y="152" width="74" height="24" rx="4" fill="#78350f" stroke="#b45309" strokeWidth="1.5" />
          <rect x="674" y="206" width="74" height="24" rx="4" fill="#78350f" stroke="#b45309" strokeWidth="1.5" />
          <rect x="592" y="137" width="24" height="16" rx="2" fill="#0f172a" stroke="#fb923c" strokeWidth="1" />
          <rect x="716" y="191" width="24" height="16" rx="2" fill="#0f172a" stroke="#fb923c" strokeWidth="1" />
        </g>

        {/* ZONE 4: REJECT CORNER ZED (Green + RIP Tombstones) */}
        <g>
          <polygon
            points="16,268 148,268 148,402 16,402"
            fill="rgba(34, 197, 94, 0.09)"
            stroke="#4ade80"
            strokeWidth="2.2"
          />
          <text x="24" y="390" fill="#4ade80" fontSize="9.2" fontWeight="800" letterSpacing="0.8">
            REJECT ({rejectedCount})
          </text>
          {[36, 60, 84].map((rx, idx) => (
            <g key={idx} transform={`translate(${rx}, ${328 + (idx % 2) * 14})`}>
              <path d="M -9 18 L -9 -4 Q 0 -16 9 -4 L 9 18 Z" fill="#64748b" stroke="#94a3b8" strokeWidth="1" />
              <text x="0" y="6" textAnchor="middle" fill="#e2e8f0" fontSize="7" fontWeight="800">
                RIP
              </text>
            </g>
          ))}
          <rect x="98" y="340" width="42" height="20" rx="4" fill="#78350f" stroke="#b45309" strokeWidth="1.5" />
        </g>

        {/* ZONE 5: DIRECTOR OMAR (Gold) */}
        <g>
          <polygon
            points="156,268 328,268 328,402 156,402"
            fill="rgba(250, 204, 21, 0.09)"
            stroke="#facc15"
            strokeWidth="2.2"
          />
          <text x="166" y="390" fill="#facc15" fontSize="9.5" fontWeight="800" letterSpacing="1">
            DIRECTOR
          </text>
          <rect x="168" y="328" width="68" height="24" rx="4" fill="#78350f" stroke="#b45309" strokeWidth="1.5" />

          <g
            transform="translate(274, 278)"
            className="cursor-pointer"
            onClick={() => omarWatching && onSelectProject(omarWatching)}
          >
            <rect
              x="0"
              y="0"
              width="46"
              height="88"
              rx="6"
              fill="#090d16"
              stroke={isOmarBusy ? '#facc15' : '#475569'}
              strokeWidth={isOmarBusy ? '2.5' : '1.5'}
            />
            {omarWatching && omarWatching.thumb_path ? (
              <image
                href={`/api/media/project/${omarWatching.id}/thumb`}
                x="3"
                y="3"
                width="40"
                height="82"
                preserveAspectRatio="xMidYMid slice"
              />
            ) : (
              <text x="23" y="47" textAnchor="middle" fill="#64748b" fontSize="8">
                9:16 TV
              </text>
            )}
          </g>
        </g>

        {/* ZONE 6: VIDEO EDITOR VEX (Fuchsia / Neon FX) */}
        <g>
          <polygon
            points="336,268 492,268 492,402 336,402"
            fill="rgba(168, 85, 247, 0.10)"
            stroke="#c084fc"
            strokeWidth="2.2"
          />
          <text x="344" y="390" fill="#d8b4fe" fontSize="9.2" fontWeight="800" letterSpacing="0.8">
            EDITOR · VEX
          </text>
          <rect x="372" y="334" width="84" height="22" rx="4" fill="#78350f" stroke="#b45309" strokeWidth="1.5" />
          <rect x="378" y="314" width="36" height="20" rx="2" fill="#0f172a" stroke="#c084fc" strokeWidth="1.1" />
          <line x1="382" y1="322" x2="410" y2="322" stroke="#f472b6" strokeWidth="2" />
          <line x1="382" y1="327" x2="404" y2="327" stroke="#38bdf8" strokeWidth="2" />
          <rect x="419" y="314" width="32" height="20" rx="2" fill="#0f172a" stroke="#f472b6" strokeWidth="1.1" />
        </g>

        {/* ZONE 7: WEB IMAGE SCOUT PIXEL (Teal) */}
        <g>
          <polygon
            points="500,268 636,268 636,402 500,402"
            fill="rgba(20, 184, 166, 0.09)"
            stroke="#2dd4bf"
            strokeWidth="2.2"
          />
          <text x="508" y="390" fill="#2dd4bf" fontSize="9.2" fontWeight="800" letterSpacing="0.8">
            SCOUT · PIXEL
          </text>
          <rect x="526" y="335" width="84" height="22" rx="4" fill="#78350f" stroke="#b45309" strokeWidth="1.5" />
          <rect x="573" y="318" width="26" height="17" rx="2" fill="#0f172a" stroke="#2dd4bf" strokeWidth="1" />
          <rect x="536" y="318" width="26" height="17" rx="2" fill="#0f172a" stroke="#2dd4bf" strokeWidth="1" />
        </g>

        {/* ZONE 8: YT PUBLISHER ATLAS (YouTube Red / SEO & Peak Timing) */}
        <g>
          <polygon
            points="644,268 784,268 784,402 644,402"
            fill="rgba(239, 68, 68, 0.10)"
            stroke="#f87171"
            strokeWidth="2.2"
          />
          <text x="652" y="390" fill="#fca5a5" fontSize="9" fontWeight="800" letterSpacing="0.7">
            UPLOAD · ATLAS
          </text>
          <rect x="670" y="335" width="88" height="22" rx="4" fill="#78350f" stroke="#b45309" strokeWidth="1.5" />
          <rect x="676" y="314" width="34" height="20" rx="3" fill="#0f172a" stroke="#f87171" strokeWidth="1.2" />
          <polygon points="690,320 690,328 698,324" fill="#ef4444" />
          <rect x="716" y="314" width="34" height="20" rx="3" fill="#0f172a" stroke="#34d399" strokeWidth="1.2" />
          <circle cx="733" cy="324" r="5" fill="none" stroke="#34d399" strokeWidth="1.2" />
          <line x1="733" y1="324" x2="733" y2="321" stroke="#34d399" strokeWidth="1.2" />
          <line x1="733" y1="324" x2="736" y2="325" stroke="#34d399" strokeWidth="1.2" />
        </g>

        {/* HR Roaming Hub Pad (Dedicated non-overlapping slot below Kairo) */}
        <g transform="translate(352, 206)">
          <rect width="156" height="52" rx="6" fill="rgba(225, 29, 72, 0.09)" stroke="#fb7185" strokeWidth="1.6" strokeDasharray="4 2" />
          <text x="10" y="45" fill="#fda4af" fontSize="8.8" fontWeight="800" letterSpacing="0.9">
            HR · MIRA HUB
          </text>
        </g>

        {/* Render all Live Characters including Roaming HR Mira */}
        {agents.map((a) => (
          <CharacterAvatar key={a.name} agent={a} />
        ))}
      </svg>
    </div>
  );
};
