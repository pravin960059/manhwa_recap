// Pipeline stage types
export type PipelineStage =
  | 'scraping'
  | 'extraction'
  | 'ocr_vlm'
  | 'scriptwriting'
  | 'voice'
  | 'subtitles'
  | 'compilation'
  | 'thumbnail'
  | 'seo_upload';

export type StageStatus = 'pending' | 'processing' | 'complete' | 'failed';

export interface StageProgress {
  stage: PipelineStage;
  status: StageStatus;
  progress: number; // 0-100
  startedAt?: string;
  completedAt?: string;
  error?: string;
}

// Chapter types
export interface Chapter {
  id: string;
  number: number;
  title: string;
  coverImage?: string;
  status: 'pending' | 'processing' | 'complete' | 'failed';
  stages: StageProgress[];
  createdAt: string;
  updatedAt: string;
  estimatedTimeRemaining?: number; // seconds
}

// Project types
export interface Project {
  id: string;
  title: string;
  manhwaTitle: string;
  coverImage?: string;
  chapters: Chapter[];
  createdAt: string;
  updatedAt: string;
}

// Character types
export type RelationshipType =
  | 'father'
  | 'mother'
  | 'lover'
  | 'rival'
  | 'ally'
  | 'enemy'
  | 'master'
  | 'student'
  | 'sibling'
  | 'friend'
  | 'unknown';

export interface Character {
  id: string;
  name: string;
  role: string;
  powerLevel?: number;
  description?: string;
  imageUrl?: string;
  firstAppearance?: number; // chapter number
  relationships: CharacterRelationship[];
  stats?: {
    level?: number;
    skills?: string[];
    shadowArmyCount?: number;
  };
}

export interface CharacterRelationship {
  targetCharacterId: string;
  type: RelationshipType;
  strength?: number; // 1-10
  description?: string;
}

// Video types
export interface VideoQuality {
  resolution: string; // e.g., "1920x1080"
  bitrate: number; // kbps
  duration: number; // seconds
  fps: number;
  codec: string;
  fileSize: number; // bytes
}

export interface VideoFile {
  id: string;
  chapterId: string;
  url: string;
  quality: VideoQuality;
  thumbnailUrl?: string;
  createdAt: string;
  status: 'processing' | 'ready' | 'failed';
  issues?: VideoIssue[];
}

export interface VideoIssue {
  type: 'duplicate_panel' | 'shaking' | 'audio_sync' | 'low_quality';
  severity: 'warning' | 'error';
  description: string;
  timestamp?: number; // seconds into video
}

// SEO types
export interface SEOMetadata {
  title: string;
  description: string;
  tags: string[];
  category: string;
  language: string;
  thumbnailUrl?: string;
}

export interface YouTubeUpload {
  videoId: string;
  status: 'pending' | 'uploading' | 'processing' | 'public' | 'private' | 'failed';
  uploadProgress?: number;
  url?: string;
  analytics?: {
    views: number;
    watchTime: number; // seconds
    ctr: number; // click-through rate
  };
}

// Pipeline configuration
export interface PipelineConfig {
  nimApiKey: string;
  ttsEngine: 'edge-tts' | 'elevenlabs' | 'kokoro';
  videoQuality: '4k' | '1080p' | '720p';
  chapterBundling: 1 | 5 | 10;
  uploadVisibility: 'public' | 'private' | 'unlisted';
  autoRetry: boolean;
  maxRetries: number;
}

// Log types
export interface LogEntry {
  timestamp: string;
  level: 'info' | 'warning' | 'error' | 'success';
  message: string;
  chapterId?: string;
  stage?: PipelineStage;
}

// API response types
export interface ApiResponse<T> {
  success: boolean;
  data?: T;
  error?: string;
}

export interface PipelineState {
  projectId: string;
  chapters: Chapter[];
  logs: LogEntry[];
  config: PipelineConfig;
  lastUpdated: string;
}