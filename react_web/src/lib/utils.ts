import { type ClassValue, clsx } from 'clsx';
import { twMerge } from 'tailwind-merge';

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function formatDuration(seconds: number): string {
  const hrs = Math.floor(seconds / 3600);
  const mins = Math.floor((seconds % 3600) / 60);
  const secs = Math.floor(seconds % 60);

  if (hrs > 0) {
    return `${hrs}:${mins.toString().padStart(2, '0')}:${secs.toString().padStart(2, '0')}`;
  }
  return `${mins}:${secs.toString().padStart(2, '0')}`;
}

export function formatFileSize(bytes: number): string {
  const units = ['B', 'KB', 'MB', 'GB'];
  let unitIndex = 0;
  let size = bytes;

  while (size >= 1024 && unitIndex < units.length - 1) {
    size /= 1024;
    unitIndex++;
  }

  return `${size.toFixed(1)} ${units[unitIndex]}`;
}

export function formatTimestamp(date: string | Date): string {
  const d = typeof date === 'string' ? new Date(date) : date;
  return d.toLocaleString('en-US', {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function getStageColor(stage: string): string {
  const colors: Record<string, string> = {
    scraping: 'text-blue-400',
    extraction: 'text-purple-400',
    ocr_vlm: 'text-indigo-400',
    scriptwriting: 'text-pink-400',
    voice: 'text-orange-400',
    subtitles: 'text-cyan-400',
    compilation: 'text-violet-400',
    thumbnail: 'text-amber-400',
    seo_upload: 'text-green-400',
  };
  return colors[stage] || 'text-gray-400';
}

export function getStatusColor(status: string): string {
  const colors: Record<string, string> = {
    pending: 'text-gray-400',
    processing: 'text-yellow-400',
    complete: 'text-green-400',
    failed: 'text-red-400',
  };
  return colors[status] || 'text-gray-400';
}

export function getStatusBg(status: string): string {
  const colors: Record<string, string> = {
    pending: 'bg-gray-400/10 border-gray-400/30',
    processing: 'bg-yellow-400/10 border-yellow-400/30',
    complete: 'bg-green-400/10 border-green-400/30',
    failed: 'bg-red-400/10 border-red-400/30',
  };
  return colors[status] || 'bg-gray-400/10 border-gray-400/30';
}

export function calculateOverallProgress(stages: Array<{ status: string; progress: number }>): number {
  if (stages.length === 0) return 0;

  const weights = [1, 1, 1.5, 1.5, 1, 0.5, 2, 0.5, 0.5]; // Different weights for each stage
  let totalWeight = 0;
  let weightedProgress = 0;

  stages.forEach((stage, index) => {
    const weight = weights[index] || 1;
    totalWeight += weight;

    if (stage.status === 'complete') {
      weightedProgress += weight * 100;
    } else if (stage.status === 'processing') {
      weightedProgress += weight * stage.progress;
    }
  });

  return Math.round(weightedProgress / totalWeight);
}

export function estimateTimeRemaining(chapters: Array<{ stages: Array<{ status: string; progress: number }> }>): number {
  const avgStageTime = 120; // 2 minutes per stage on average

  let remainingStages = 0;
  chapters.forEach(chapter => {
    chapter.stages.forEach(stage => {
      if (stage.status === 'pending' || stage.status === 'processing') {
        remainingStages += stage.status === 'processing' ? (100 - stage.progress) / 100 : 1;
      }
    });
  });

  return Math.round(remainingStages * avgStageTime);
}

export function getRelationshipColor(type: string): string {
  const colors: Record<string, string> = {
    father: '#3b82f6',
    mother: '#ec4899',
    lover: '#ef4444',
    rival: '#f97316',
    ally: '#22c55e',
    enemy: '#7f1d1d',
    master: '#8b5cf6',
    student: '#06b6d4',
    sibling: '#14b8a6',
    friend: '#84cc16',
  };
  return colors[type] || '#9ca3af';
}

export function truncateText(text: string, maxLength: number): string {
  if (text.length <= maxLength) return text;
  return text.slice(0, maxLength - 3) + '...';
}

export function getStageIcon(stage: string): string {
  const icons: Record<string, string> = {
    scraping: 'download',
    extraction: 'layers',
    ocr_vlm: 'scan',
    scriptwriting: 'file-text',
    voice: 'mic',
    subtitles: 'captions',
    compilation: 'film',
    thumbnail: 'image',
    seo_upload: 'upload',
  };
  return icons[stage] || 'circle';
}