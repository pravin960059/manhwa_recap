import type {} from '../types';

const BASE_URL = '/api';

export async function fetchStatus(): Promise<any> {
  try {
    const response = await fetch(`${BASE_URL}/status`);
    if (!response.ok) throw new Error('Failed to fetch status');
    return await response.json();
  } catch (error) {
    console.error('Failed to fetch status:', error);
    throw error;
  }
}

export async function fetchProjects(): Promise<any> {
  try {
    const response = await fetch(`${BASE_URL}/projects`);
    if (!response.ok) throw new Error('Failed to fetch projects');
    return await response.json();
  } catch (error) {
    console.error('Failed to fetch projects:', error);
    throw error;
  }
}

export async function fetchConfig(): Promise<any> {
  try {
    const response = await fetch(`${BASE_URL}/config`);
    if (!response.ok) throw new Error('Failed to fetch config');
    return await response.json();
  } catch (error) {
    console.error('Failed to fetch config:', error);
    throw error;
  }
}

export async function fetchPanels(): Promise<any> {
  try {
    const response = await fetch(`${BASE_URL}/panels`);
    if (!response.ok) throw new Error('Failed to fetch panels');
    return await response.json();
  } catch (error) {
    console.error('Failed to fetch panels:', error);
    throw error;
  }
}

export async function fetchScrapedPages(): Promise<any> {
  try {
    const response = await fetch(`${BASE_URL}/scraped_pages`);
    if (!response.ok) throw new Error('Failed to fetch scraped pages');
    return await response.json();
  } catch (error) {
    console.error('Failed to fetch scraped pages:', error);
    throw error;
  }
}

export async function fetchThinkingLog(): Promise<any> {
  try {
    const response = await fetch(`${BASE_URL}/thinking_log`);
    if (!response.ok) throw new Error('Failed to fetch thinking log');
    return await response.json();
  } catch (error) {
    console.error('Failed to fetch thinking log:', error);
    throw error;
  }
}

export async function fetchMusicLibrary(): Promise<any> {
  try {
    const response = await fetch(`${BASE_URL}/music_library`);
    if (!response.ok) throw new Error('Failed to fetch music library');
    return await response.json();
  } catch (error) {
    console.error('Failed to fetch music library:', error);
    throw error;
  }
}

export async function loadScript(): Promise<any> {
  try {
    const response = await fetch(`${BASE_URL}/load_script`);
    if (!response.ok) throw new Error('Failed to load script');
    return await response.json();
  } catch (error) {
    console.error('Failed to load script:', error);
    throw error;
  }
}

export async function saveConfig(config: any): Promise<any> {
  try {
    const response = await fetch(`${BASE_URL}/config`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(config),
    });
    if (!response.ok) throw new Error('Failed to save config');
    return await response.json();
  } catch (error) {
    console.error('Failed to save config:', error);
    throw error;
  }
}

export async function scrapeUrl(url: string): Promise<any> {
  try {
    const response = await fetch(`${BASE_URL}/scrape`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url }),
    });
    if (!response.ok) throw new Error('Failed to scrape');
    return await response.json();
  } catch (error) {
    console.error('Failed to scrape:', error);
    throw error;
  }
}

export async function scrapeSequence(url: string): Promise<any> {
  try {
    const response = await fetch(`${BASE_URL}/scrape_sequence`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url }),
    });
    if (!response.ok) throw new Error('Failed to scrape sequence');
    return await response.json();
  } catch (error) {
    console.error('Failed to scrape sequence:', error);
    throw error;
  }
}

export async function batchGenerate(data: any): Promise<any> {
  try {
    const response = await fetch(`${BASE_URL}/batch_generate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    });
    if (!response.ok) throw new Error('Failed to batch generate');
    return await response.json();
  } catch (error) {
    console.error('Failed to batch generate:', error);
    throw error;
  }
}

export async function cancelProcess(): Promise<any> {
  try {
    const response = await fetch(`${BASE_URL}/cancel`, {
      method: 'POST',
    });
    if (!response.ok) throw new Error('Failed to cancel');
    return await response.json();
  } catch (error) {
    console.error('Failed to cancel:', error);
    throw error;
  }
}

export async function switchProject(project: string, chapter: number): Promise<any> {
  try {
    const response = await fetch(`${BASE_URL}/switch_project`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ project, chapter }),
    });
    if (!response.ok) throw new Error('Failed to switch project');
    return await response.json();
  } catch (error) {
    console.error('Failed to switch project:', error);
    throw error;
  }
}

export async function deleteProject(project: string, chapter?: number): Promise<any> {
  try {
    const response = await fetch(`${BASE_URL}/delete_project`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ project, chapter }),
    });
    if (!response.ok) throw new Error('Failed to delete project');
    return await response.json();
  } catch (error) {
    console.error('Failed to delete project:', error);
    throw error;
  }
}

export async function clearData(): Promise<any> {
  try {
    const response = await fetch(`${BASE_URL}/clear_data`, {
      method: 'POST',
    });
    if (!response.ok) throw new Error('Failed to clear data');
    return await response.json();
  } catch (error) {
    console.error('Failed to clear data:', error);
    throw error;
  }
}

export async function saveScript(script: string): Promise<any> {
  try {
    const response = await fetch(`${BASE_URL}/save_script`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ script }),
    });
    if (!response.ok) throw new Error('Failed to save script');
    return await response.json();
  } catch (error) {
    console.error('Failed to save script:', error);
    throw error;
  }
}

export async function generateScript(style: string, hook: string): Promise<any> {
  try {
    const response = await fetch(`${BASE_URL}/generate_script`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ style, hook }),
    });
    if (!response.ok) throw new Error('Failed to generate script');
    return await response.json();
  } catch (error) {
    console.error('Failed to generate script:', error);
    throw error;
  }
}

export async function generateVoice(voice: string): Promise<any> {
  try {
    const response = await fetch(`${BASE_URL}/generate_voice`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ voice }),
    });
    if (!response.ok) throw new Error('Failed to generate voice');
    return await response.json();
  } catch (error) {
    console.error('Failed to generate voice:', error);
    throw error;
  }
}

export async function compile(options: any): Promise<any> {
  try {
    const response = await fetch(`${BASE_URL}/compile`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(options),
    });
    if (!response.ok) throw new Error('Failed to compile');
    return await response.json();
  } catch (error) {
    console.error('Failed to compile:', error);
    throw error;
  }
}

export async function savePanels(panels: any[]): Promise<any> {
  try {
    const response = await fetch(`${BASE_URL}/save_panels`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(panels),
    });
    if (!response.ok) throw new Error('Failed to save panels');
    return await response.json();
  } catch (error) {
    console.error('Failed to save panels:', error);
    throw error;
  }
}

export async function saveFrameEffects(effects: any[]): Promise<any> {
  try {
    const response = await fetch(`${BASE_URL}/save_frame_effects`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(effects),
    });
    if (!response.ok) throw new Error('Failed to save frame effects');
    return await response.json();
  } catch (error) {
    console.error('Failed to save frame effects:', error);
    throw error;
  }
}

export async function saveMusic(library: any): Promise<any> {
  try {
    const response = await fetch(`${BASE_URL}/save_music`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ music_library: library }),
    });
    if (!response.ok) throw new Error('Failed to save music');
    return await response.json();
  } catch (error) {
    console.error('Failed to save music:', error);
    throw error;
  }
}

export async function uploadMusic(file: File): Promise<any> {
  const formData = new FormData();
  formData.append('file', file);
  
  try {
    const response = await fetch(`${BASE_URL}/upload_music`, {
      method: 'POST',
      body: formData,
    });
    if (!response.ok) throw new Error('Failed to upload music');
    return await response.json();
  } catch (error) {
    console.error('Failed to upload music:', error);
    throw error;
  }
}

export async function uploadPdf(file: File): Promise<any> {
  const formData = new FormData();
  formData.append('file', file);
  
  try {
    const response = await fetch(`${BASE_URL}/upload_pdf`, {
      method: 'POST',
      body: formData,
    });
    if (!response.ok) throw new Error('Failed to upload PDF');
    return await response.json();
  } catch (error) {
    console.error('Failed to upload PDF:', error);
    throw error;
  }
}

export async function cropPanel(filename: string, params: any): Promise<any> {
  try {
    const response = await fetch(`${BASE_URL}/crop_panel`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ filename, ...params }),
    });
    if (!response.ok) throw new Error('Failed to crop panel');
    return await response.json();
  } catch (error) {
    console.error('Failed to crop panel:', error);
    throw error;
  }
}

export async function restorePanel(filename: string): Promise<any> {
  try {
    const response = await fetch(`${BASE_URL}/restore_crop`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ filename }),
    });
    if (!response.ok) throw new Error('Failed to restore panel');
    return await response.json();
  } catch (error) {
    console.error('Failed to restore panel:', error);
    throw error;
  }
}

export async function replacePanel(filename: string, scrapedFilename: string): Promise<any> {
  try {
    const response = await fetch(`${BASE_URL}/replace_panel`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ filename, scraped_filename: scrapedFilename }),
    });
    if (!response.ok) throw new Error('Failed to replace panel');
    return await response.json();
  } catch (error) {
    console.error('Failed to replace panel:', error);
    throw error;
  }
}