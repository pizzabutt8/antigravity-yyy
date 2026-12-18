export interface AgentState {
  name: string;
  role: string;
  zone: string;
  status_text: string;
  badge_text: string;
  progress: number;
  target_zone: string;
  carrying: string;
  skill_score?: number;
  hr_note?: string;
  updated_at: string;
}

export interface MatchedBeat {
  beat_index?: number;
  spoken_text: string;
  caption_text: string;
  emotion: string;
  emoji: string;
  visual_keywords?: string[];
  start_sec?: number;
  end_sec?: number;
  image_id?: string;
  image_name?: string;
  thumb_path?: string;
  image_caption?: string;
}

export interface ScriptObj {
  title_hindi?: string;
  description_hindi?: string;
  tags?: string[];
  full_spoken_text?: string;
  word_count?: number;
  beats?: MatchedBeat[];
}

export interface ProjectItem {
  id: string;
  title: string;
  topic: string;
  category: string;
  status: string;
  assigned_worker: string;
  current_stage: string;
  stage_progress: number;
  stage_detail: string;
  script: ScriptObj;
  voice_path: string;
  word_timings: MatchedBeat[];
  matched_beats: MatchedBeat[];
  gameplay_id: string;
  video_path: string;
  thumb_path: string;
  duration_sec: number;
  video_speed?: number;
  quality_score: number;
  quality_notes: string;
  rejection_reason: string;
  seo?: AtlasSeoStrategy;
  youtube_video_id: string;
  youtube_url: string;
  publish_status: string;
  scheduled_for: string | null;
  published_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface AtlasAudienceWindows {
  analyzed_at?: string;
  channel_title?: string;
  timezone: string;
  primary_country?: string;
  analyzed_videos?: number;
  timestamped_videos?: number;
  peak_windows: string[];
  best_hours?: number[];
  current_local_time: string;
  is_audience_active_now: boolean;
  recommended_mode: string;
  next_peak_utc_iso: string;
  next_peak_local_label: string;
  active_reason: string;
}

export interface AtlasSeoStrategy {
  analyzed_at?: string;
  seo_title: string;
  seo_description: string;
  seo_tags: string[];
  seo_keywords: string[];
  detected_entities?: string[];
  seo_reasoning: string;
  audience?: AtlasAudienceWindows;
  last_timing_decision?: string;
}

export interface ActivityLog {
  id: number;
  agent: string;
  level: string;
  message: string;
  project_id: string;
  created_at: string;
}

export interface ScheduleConfig {
  id: string;
  enabled: boolean | number;
  daily_time_local: string;
  timezone: string;
  privacy_status: string;
  auto_approve_scripts: boolean | number;
  auto_publish: boolean | number;
  min_director_score: number;
  categories: string[];
  last_run_at: string | null;
  next_run_at: string | null;
}

export interface StudioSettings {
  caption_script_mode: 'devanagari' | 'hinglish';
  manual_approval_gate: boolean;
  auto_continuous_mode?: boolean;
  auto_cleanup_rejected: boolean;
  selected_category: string;
  active_categories: string[];
  video_speed?: number;
}

export interface ImagePack {
  id: string;
  name: string;
  source_type: string;
  folder_path: string;
  total_images: number;
  analyzed_images: number;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface ImageAsset {
  id: string;
  pack_id: string;
  file_path: string;
  file_name: string;
  width: number;
  height: number;
  caption: string;
  emotions: string[];
  keywords: string[];
  energy: string;
  asset_role?: string;
  mc_category?: string;
  is_transparent?: number;
  analyzed: number;
  analysis_source: string;
  usage_count: number;
}

export interface GameplayAsset {
  id: string;
  title: string;
  file_path: string;
  source_type: string;
  drive_file_id?: string;
  file_size_bytes?: number;
  drive_web_view_link?: string;
  duration_sec: number;
  width: number;
  height: number;
  fps: number;
  is_active: number;
  created_at?: string;
}

export interface ConnectorItem {
  id: string;
  name: string;
  category: string;
  kind: string;
  description: string;
  status: string;
  config: Record<string, any>;
  capabilities: string[];
  is_custom: boolean;
  last_tested_at: string | null;
  last_error: string;
  secrets_configured: string[];
  secrets_masked: Record<string, string>;
}

export interface ConnectorTemplate {
  template_id: string;
  name: string;
  category: string;
  kind: string;
  description: string;
  default_config: Record<string, any>;
  capabilities: string[];
}

export interface ChannelRecord {
  id: string;
  role: 'mine' | 'example';
  url_or_handle: string;
  channel_id: string;
  title: string;
  description: string;
  subscriber_count: number;
  video_count: number;
  videos: Array<{
    video_id: string;
    title: string;
    views: number;
    duration_sec?: number;
    avg_view_percentage?: number;
    url: string;
  }>;
  style_blueprint: Record<string, any>;
  analytics_summary: Record<string, any>;
  last_analyzed_at: string | null;
}

export interface VoiceConfig {
  voice_name: string;
  voice_preset: string;
  pitch_semitones: number;
  speed: number;
  catalog: Array<{ id: string; label: string; lang: string }>;
  presets: Record<string, { label: string; pitch: number; speed: number }>;
}

export interface StudioState {
  model_summary: string;
  agents: AgentState[];
  projects: ProjectItem[];
  logs: ActivityLog[];
  schedule: ScheduleConfig;
  settings: StudioSettings;
  voice_config?: VoiceConfig;
  kairo_directives?: Record<string, any>;
  pack_summary: {
    packs: ImagePack[];
    total_images: number;
    analyzed_images: number;
    total_mb: number;
  };
  gameplay_count: number;
}
