import { useState, useEffect, useRef, useCallback, useMemo } from 'react';
import {
  Search, ChevronDown, Bell,
  LayoutDashboard, Library, FileVideo, History, Settings, LifeBuoy, X, AlertCircle, CheckCircle2
} from 'lucide-react';

interface Project {
  chapters: number[];
}

interface ChapterTask {
  num: number;
  url: string;
}

interface Toast {
  id: number;
  type: 'error' | 'success' | 'info';
  message: string;
}

interface AppStatus {
  stage: string; progress: number; message: string; logs: string; log_content: string;
  batch_details: string; current_chapter?: string;
}

interface LogEntry {
  text: string;
  level: 'error' | 'warn' | 'success' | 'info';
}

type ActiveView = 'dashboard' | 'library' | 'create' | 'history' | 'settings' | 'support';

function App() {
  const [projects, setProjects] = useState<Record<string, Project>>({});
  const [activeProject, setActiveProject] = useState('');
  const [loadingProjects, setLoadingProjects] = useState(true);

  const [status, setStatus] = useState<AppStatus>({
    stage: 'idle', progress: 0, message: '', logs: '', log_content: '', batch_details: ''
  });

  const [scrapeUrl, setScrapeUrl] = useState('');
  const [sequenceChapters, setSequenceChapters] = useState<ChapterTask[]>([]);
  const [selectedChapters, setSelectedChapters] = useState<number[]>([]);

  const [mode, setMode] = useState<'sequence' | 'single' | 'custom' | 'pdf'>('sequence');

  const [startCh, setStartCh] = useState('');
  const [endCh, setEndCh] = useState('');
  const [pdfPath, setPdfPath] = useState('');

  const [progressMinimized, setProgressMinimized] = useState(false);
  const [showLogs, setShowLogs] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [filterTab, setFilterTab] = useState<'all' | 'selected' | 'generated'>('all');
  const [batchChapters, setBatchChapters] = useState<number[]>([]);

  const [activeView, setActiveView] = useState<ActiveView>('create');
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [fetchingSequence, setFetchingSequence] = useState(false);

  const logRef = useRef<HTMLDivElement>(null);
  const toastIdRef = useRef(0);

  const addToast = useCallback((type: Toast['type'], message: string) => {
    const id = ++toastIdRef.current;
    setToasts(prev => [...prev, { id, type, message }]);
    setTimeout(() => {
      setToasts(prev => prev.filter(t => t.id !== id));
    }, 5000);
  }, []);

  const dismissToast = useCallback((id: number) => {
    setToasts(prev => prev.filter(t => t.id !== id));
  }, []);

  const fetchProjects = useCallback(async () => {
    try {
      setLoadingProjects(true);
      const res = await fetch('/api/projects?t=' + Date.now());
      const data = await res.json();
      setProjects(data.projects || {});
      if (data.active_project) setActiveProject(data.active_project);
    } catch {
      addToast('error', 'Failed to load projects. Is the server running?');
    } finally {
      setLoadingProjects(false);
    }
  }, [addToast]);

  const pollStatus = useCallback(async () => {
    try {
      const res = await fetch('/api/status');
      const data = await res.json();
      setStatus(prev => {
        if (data.stage !== 'idle' && data.stage !== 'error' && prev.stage === 'idle') {
          setProgressMinimized(false);
        }
        const prevSt = prev.stage;
        if (prevSt !== 'idle' && data.stage === 'idle' && prev.progress >= 100) {
          addToast('success', 'Batch generation completed!');
        }
        return data;
      });
    } catch {
      /* connection may temporarily fail */
    }
  }, [addToast]);

  useEffect(() => {
    /* eslint-disable-next-line react-hooks/set-state-in-effect -- intentional: init async data */
    fetchProjects();
    const iv = setInterval(pollStatus, 1500);
    return () => clearInterval(iv);
  }, [fetchProjects, pollStatus]);

  useEffect(() => {
    if (logRef.current) {
      logRef.current.scrollTop = logRef.current.scrollHeight;
    }
  }, [status.logs, status.log_content, showLogs]);

  const derivedChapterRange = useMemo(() => {
    if (mode !== 'custom' && mode !== 'single') return null;
    const s = parseInt(startCh);
    if (isNaN(s)) return null;
    const e = parseInt(endCh);
    const end = isNaN(e) ? s : e;
    const nums: number[] = [];
    for (let i = s; i <= end; i++) nums.push(i);
    return nums;
  }, [startCh, endCh, mode]);

  const effectiveSelectedChapters = useMemo(() => {
    if (derivedChapterRange && mode !== 'sequence') {
      return derivedChapterRange;
    }
    return selectedChapters;
  }, [derivedChapterRange, mode, selectedChapters]);

  const handleSwitchProject = async (project: string) => {
    if (!project) return;
    try {
      const res = await fetch('/api/switch_project', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ project, chapter: 1 })
      });
      const data = await res.json();
      if (data.success) {
        setActiveProject(project);
        setSequenceChapters([]);
        setSelectedChapters([]);
        setScrapeUrl('');
        fetchProjects();
        addToast('success', `Switched to project: ${project}`);
      } else {
        addToast('error', data.error || 'Failed to switch project');
      }
    } catch {
      addToast('error', 'Failed to switch project');
    }
  };

  const handleFetchSequence = async () => {
    if (!scrapeUrl) return addToast('error', 'Enter a URL first');
    try {
      setFetchingSequence(true);
      const res = await fetch('/api/scrape_sequence', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url: scrapeUrl })
      });
      const data = await res.json();
      if (data.status === 'success') {
        setSequenceChapters(data.chapters || []);
        const nums = (data.chapters || []).map((c: ChapterTask) => c.num);
        setSelectedChapters(nums);
        addToast('success', `Found ${nums.length} chapters`);
      } else {
        addToast('error', data.error || 'Failed to fetch chapters');
      }
    } catch {
      addToast('error', 'Error fetching chapter sequence');
    } finally {
      setFetchingSequence(false);
    }
  };

  const toggleChapter = (num: number) => {
    setSelectedChapters(prev =>
      prev.includes(num) ? prev.filter(c => c !== num) : [...prev, num]
    );
  };

  const selectUnprocessed = () => {
    const existing = projects[activeProject]?.chapters || [];
    const unprocessed = sequenceChapters.filter(c => !existing.includes(c.num)).map(c => c.num);
    setSelectedChapters(unprocessed);
  };

  const handlePdfUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const fd = new FormData();
    fd.append('file', file);
    try {
      const res = await fetch('/api/upload_pdf', { method: 'POST', body: fd }).then(r => r.json());
      if (res.pdf_path) setPdfPath(res.pdf_path);
      addToast('success', 'PDF uploaded successfully');
    } catch {
      addToast('error', 'PDF upload failed');
    }
  };

  const handleStart = async () => {
    if (!activeProject) return addToast('error', 'Select a project first');

    let payload: Record<string, unknown> = { project: activeProject, mode };
    let list: number[] = [];

    if (mode === 'sequence') {
      const tasks = sequenceChapters.filter(c => effectiveSelectedChapters.includes(c.num));
      if (!tasks.length) return addToast('error', 'Select at least one chapter');
      payload = { ...payload, mode: 'tasks', tasks };
      list = [...effectiveSelectedChapters].sort((a, b) => a - b);
    } else if (mode === 'single' || mode === 'custom') {
      if (effectiveSelectedChapters.length === 0) return addToast('error', 'Select at least one chapter');
      payload = { ...payload, mode: 'custom', chapters: [...effectiveSelectedChapters].sort((a, b) => a - b) };
      list = [...effectiveSelectedChapters].sort((a, b) => a - b);
    } else if (mode === 'pdf') {
      if (!pdfPath) return addToast('error', 'Upload a PDF first');
      payload = { ...payload, pdf_path: pdfPath };
      list = [1];
    }

    setBatchChapters(list);

    try {
      await fetch('/api/batch_generate', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      setProgressMinimized(false);
      addToast('info', `Starting generation for ${list.length} chapter(s)...`);
    } catch {
      addToast('error', 'Error starting generation process');
    }
  };

  const handleCancel = async () => {
    await fetch('/api/cancel', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    addToast('info', 'Cancellation requested');
  };

  const handleNewProject = (name: string) => {
    const cleanName = name.trim().toLowerCase().replace(/\s+/g, '-');
    handleSwitchProject(cleanName);
  };

  const handleProjectSelect = (e: React.ChangeEvent<HTMLSelectElement>) => {
    const val = e.target.value;
    if (val === '__new__') {
      const name = prompt('Enter new project name:');
      if (name) handleNewProject(name);
    } else if (val) {
      handleSwitchProject(val);
    }
  };

  const existingChs = projects[activeProject]?.chapters || [];
  const isRunning = status.stage !== 'idle' && status.stage !== 'error';
  const isCompleted = status.progress >= 100 && !isRunning;

  const getGridChapters = () => {
    const existing = (projects[activeProject]?.chapters || []).map(num => ({
      num, url: `Local Storage - Chapter ${num}`, exists: true
    }));
    if (mode === 'sequence') {
      const seqMap = new Map<number, { num: number; url: string; exists: boolean }>();
      existing.forEach(ch => seqMap.set(ch.num, ch));
      sequenceChapters.forEach(c => seqMap.set(c.num, { num: c.num, url: c.url, exists: existingChs.includes(c.num) }));
      return Array.from(seqMap.values()).sort((a, b) => a.num - b.num);
    } else if (mode === 'single' || mode === 'custom') {
      const s = parseInt(startCh);
      const e = parseInt(endCh);
      const seqMap = new Map<number, { num: number; url: string; exists: boolean }>();
      existing.forEach(ch => seqMap.set(ch.num, ch));
      if (!isNaN(s)) {
        const end = isNaN(e) ? s : e;
        const limit = Math.min(s + 100, end);
        for (let i = s; i <= limit; i++) {
          seqMap.set(i, { num: i, url: `${scrapeUrl || 'Custom Source'} - Chapter ${i}`, exists: existingChs.includes(i) });
        }
      }
      return Array.from(seqMap.values()).sort((a, b) => a.num - b.num);
    } else {
      const seqMap = new Map<number, { num: number; url: string; exists: boolean }>();
      existing.forEach(ch => seqMap.set(ch.num, ch));
      seqMap.set(1, { num: 1, url: pdfPath || 'Source PDF', exists: existingChs.includes(1) });
      return Array.from(seqMap.values()).sort((a, b) => a.num - b.num);
    }
  };

  const getFilteredGridChapters = () => {
    let chs = getGridChapters();
    if (searchQuery) {
      chs = chs.filter(c => c.num.toString().includes(searchQuery));
    }
    if (filterTab === 'selected') {
      chs = chs.filter(c => effectiveSelectedChapters.includes(c.num));
    } else if (filterTab === 'generated') {
      chs = chs.filter(c => c.exists);
    }
    return chs;
  };

  const getChapterProgressDetails = () => {
    const sorted = [...batchChapters].sort((a, b) => a - b);
    if (sorted.length === 0) return [];

    let currentCh = sorted[0];
    if (status.current_chapter) {
      currentCh = parseInt(status.current_chapter);
    } else {
      const match = status.batch_details?.match(/Chapter\s+(\d+)/i) || status.logs?.match(/Starting Chapter\s+(\d+)/i);
      if (match) currentCh = parseInt(match[1]);
    }

    return sorted.map(num => {
      const stage = status.stage || '';
      const prog = status.progress || 0;

      if (num < currentCh) {
        return { num, status: 'completed' as const, scrapingPct: 100, summaryPct: 100, videoGenPct: 100, text: 'Done' };
      } else if (num === currentCh && !isCompleted) {
        let scrapingPct: number;
        let summaryPct = 0;
        let videoGenPct = 0;
        const stepText = status.message || status.stage || 'Initializing...';
        let stepStatus: 'completed' | 'processing' | 'scraping' | 'pending' = 'processing';

        if (stage === 'run_scraper') {
          stepStatus = 'scraping';
          scrapingPct = Math.min(100, prog * 4);
        } else if (stage === 'run_extractor') {
          scrapingPct = 100;
          summaryPct = Math.min(100, (prog - 15) * 5);
        } else if (['run_scriptwriter', 'run_voice'].includes(stage)) {
          scrapingPct = 100;
          summaryPct = 100;
          videoGenPct = Math.min(100, (prog - 45) * 4);
        } else if (['run_compiler', 'run_thumbnail'].includes(stage)) {
          scrapingPct = 100;
          summaryPct = 100;
          videoGenPct = Math.min(100, prog);
        } else {
          scrapingPct = 100;
          summaryPct = 100;
          videoGenPct = Math.min(100, prog);
          if (prog < 25) {
            stepStatus = 'scraping';
            scrapingPct = Math.min(100, prog * 4);
            summaryPct = 0;
            videoGenPct = 0;
          } else if (prog < 70) {
            scrapingPct = 100;
            summaryPct = Math.min(100, (prog - 25) * 2.2);
            videoGenPct = 0;
          }
        }

        return {
          num, status: stepStatus,
          scrapingPct: Math.round(scrapingPct),
          summaryPct: Math.round(summaryPct),
          videoGenPct: Math.round(videoGenPct),
          text: stepText
        };
      } else {
        return {
          num, status: isCompleted ? 'completed' as const : 'pending' as const,
          scrapingPct: isCompleted ? 100 : 0,
          summaryPct: isCompleted ? 100 : 0,
          videoGenPct: isCompleted ? 100 : 0,
          text: isCompleted ? 'Done' : 'Queued'
        };
      }
    });
  };

  const filteredGridChs = getFilteredGridChapters();
  const progressDetails = getChapterProgressDetails();
  const parsedLogs = useMemo<LogEntry[]>(() => {
    const raw = status.logs || status.log_content || '';
    const lines = raw.split('\n').filter(Boolean);
    const last = lines.slice(-200);
    return last.map(text => {
      const lower = text.toLowerCase();
      let level: LogEntry['level'] = 'info';
      if (/error|fail|❌|exception|traceback/i.test(lower)) level = 'error';
      else if (/warn|⚠️|注意/i.test(lower)) level = 'warn';
      else if (/✓|✅|done|completed|success|finished/i.test(lower)) level = 'success';
      return { text, level };
    });
  }, [status.logs, status.log_content]);

  const showProgressPanel = isRunning || isCompleted || status.log_content || status.logs || batchChapters.length > 0;
  const showEmptyGrid = filteredGridChs.length === 0 && !loadingProjects;

  const renderSkeletonGrid = () => (
    <div className="chapters-grid">
      {[1, 2, 3, 4, 5, 6].map(i => (
        <div key={i} className="chapter-card" style={{ pointerEvents: 'none' }}>
          <div className="skeleton skeleton-text short" />
          <div className="skeleton skeleton-card" />
          <div className="skeleton skeleton-text" />
        </div>
      ))}
    </div>
  );

  const renderToasts = () => (
    <div className="toast-container">
      {toasts.map(t => (
        <div key={t.id} className={`toast toast-${t.type}`}>
          {t.type === 'error' && <AlertCircle size={16} />}
          {t.type === 'success' && <CheckCircle2 size={16} />}
          {t.type === 'info' && <AlertCircle size={16} />}
          {t.message}
          <button className="close-btn" onClick={() => dismissToast(t.id)}><X size={14} /></button>
        </div>
      ))}
    </div>
  );

  const renderSidebar = () => {
    const navItems: { view: ActiveView; icon: React.ElementType; label: string }[] = [
      { view: 'dashboard', icon: LayoutDashboard, label: 'Dashboard' },
      { view: 'library', icon: Library, label: 'Project Library' },
      { view: 'create', icon: FileVideo, label: 'Create Recap' },
      { view: 'history', icon: History, label: 'History' },
    ];
    const bottomItems: { view: ActiveView; icon: React.ElementType; label: string }[] = [
      { view: 'settings', icon: Settings, label: 'Settings' },
      { view: 'support', icon: LifeBuoy, label: 'Support' },
    ];

    return (
      <aside className="sidebar">
        <div className="brand">
          <svg viewBox="0 0 24 24">
            <path d="M12 2L2 7l10 5 10-5-10-5zM2 17l10 5 10-5M2 12l10 5 10-5" stroke="currentColor" strokeWidth="2" fill="none" strokeLinejoin="round" />
          </svg>
          RECAP <span>AI</span>
        </div>
        <nav className="nav-group">
          {navItems.map(({ view, icon: Icon, label }) => (
            <a key={view} className={`nav-item ${activeView === view ? 'active' : ''}`} onClick={() => setActiveView(view)}>
              <Icon size={18} /> {label}
            </a>
          ))}
        </nav>
        <nav className="nav-group mt-auto">
          {bottomItems.map(({ view, icon: Icon, label }) => (
            <a key={view} className={`nav-item ${activeView === view ? 'active' : ''}`} onClick={() => setActiveView(view)}>
              <Icon size={18} /> {label}
            </a>
          ))}
        </nav>
      </aside>
    );
  };

  const renderMainContent = () => (
    <main className="main">
      <header className="header">
        <h1 className="header-title">AI Manhwa Recap Generator</h1>
        <div className="header-actions">
          <div className="search-box">
            <Search size={16} />
            <input
              type="text"
              placeholder="Search Chapter #"
              value={searchQuery}
              onChange={e => setSearchQuery(e.target.value)}
            />
          </div>
          <div className="notifications">
            <Bell size={20} />
            <div className="badge-dot" />
          </div>
          <div className="user-profile">
            <div className="avatar">
              <img src="https://images.unsplash.com/photo-1599566150163-29194dcaad36?auto=format&fit=crop&q=80&w=100&h=100" alt="Avatar" />
            </div>
            <div className="user-info">
              <span className="user-name">Creator</span>
              <span className="pro-badge">Pro</span>
            </div>
            <ChevronDown className="dropdown-icon" size={16} />
          </div>
        </div>
      </header>

      <div className="content">
        <div className="toolbar">
          <div className="project-select">
            <img
              src="https://images.unsplash.com/photo-1578632767115-351597cf2477?auto=format&fit=crop&q=80&w=100&h=100"
              className="project-thumb" alt="Thumb"
            />
            <div className="project-meta">
              <div className="project-title">{activeProject || 'Select Project'}</div>
              <div className="project-status">
                {activeProject ? 'Ongoing' : 'No Project Selected'}
                {activeProject && <span> &bull; {existingChs.length} ch</span>}
              </div>
            </div>
            <ChevronDown className="dropdown-icon" size={16} style={{ marginLeft: 'auto' }} />
            <select value={activeProject} onChange={handleProjectSelect}>
              <option value="">-- Select Project --</option>
              {Object.keys(projects).map(p => <option key={p} value={p}>{p}</option>)}
              <option value="__new__">+ Create New Project...</option>
            </select>
          </div>

          <div className="search-box" style={{ background: 'var(--surface)' }}>
            <Search size={16} />
            <input
              type="text"
              placeholder="Search Chapter #"
              value={searchQuery}
              onChange={e => setSearchQuery(e.target.value)}
            />
          </div>

          <div className="filter-tabs" style={{ marginLeft: 'auto' }}>
            <button className={`filter-tab ${filterTab === 'all' ? 'active' : ''}`} onClick={() => setFilterTab('all')}>All Chapters</button>
            <button className={`filter-tab ${filterTab === 'selected' ? 'active' : ''}`} onClick={() => setFilterTab('selected')}>Selected</button>
            <button className={`filter-tab ${filterTab === 'generated' ? 'active' : ''}`} onClick={() => setFilterTab('generated')}>Generated</button>
          </div>
        </div>

        <div className="left-col">
          <div className="section-title">
            <h2><span className="step-badge">1</span> Select Chapters (Grid Selection)</h2>
            <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
              <span className="section-meta">{effectiveSelectedChapters.length} Chapters Selected</span>
              {mode === 'sequence' && (
                <>
                  <button className="btn btn-secondary" style={{ padding: '4px 10px', fontSize: '11px' }} onClick={selectUnprocessed}>Select Unprocessed</button>
                  <button className="btn btn-secondary" style={{ padding: '4px 10px', fontSize: '11px' }} onClick={() => setSelectedChapters([])}>Clear All</button>
                </>
              )}
            </div>
          </div>

          {loadingProjects ? renderSkeletonGrid() : (
            <div className="chapters-grid">
              {filteredGridChs.map(c => {
                const selected = effectiveSelectedChapters.includes(c.num);
                return (
                  <div
                    key={c.num}
                    className={`chapter-card ${selected ? 'selected' : ''}`}
                    onClick={() => mode === 'sequence' && toggleChapter(c.num)}
                    style={{ cursor: mode === 'sequence' ? 'pointer' : 'default' }}
                  >
                    <div className="card-header">
                      Ch {c.num}
                      <div className="checkbox">
                        <svg viewBox="0 0 24 24">
                          <polyline points="20 6 9 17 4 12" />
                        </svg>
                      </div>
                    </div>
                    <div className="card-thumb">
                      <img
                        src={`https://images.unsplash.com/photo-1607604276583-eef5d076aa5f?auto=format&fit=crop&q=80&w=300&h=150&sig=${c.num}`}
                        alt={`Ch ${c.num}`}
                        style={{ width: '100%', height: '100%', objectFit: 'cover' }}
                        loading="lazy"
                      />
                      {c.exists && <div className="card-pill ready">Recap Ready</div>}
                      {!c.exists && selected && <div className="card-pill selected">Selected</div>}
                      {c.exists && selected && <div className="card-pill generated">Generated</div>}
                    </div>
                    <div className="card-details">
                      <div className="title-row">Titles: <span>{activeProject || 'Solo Leveling'}</span></div>
                      <div className="date-row">Date: Aug 12, 2021</div>
                    </div>
                  </div>
                );
              })}
              {showEmptyGrid && (
                <div className="empty-state" style={{ gridColumn: '1 / -1' }}>
                  <Search size={40} />
                  <p>No chapters found. Enter source URL or select another filter.</p>
                </div>
              )}
            </div>
          )}
        </div>

        <div className="right-col">
          <div className="section-title">
            <h2><span className="step-badge">2</span> Input Source URL & Scrape</h2>
          </div>

          <div className="panel">
            <div className="btn-row" style={{ marginBottom: '20px' }}>
              {(['sequence', 'single', 'custom', 'pdf'] as const).map(m => (
                <button
                  key={m}
                  className={`btn ${mode === m ? 'btn-primary' : 'btn-secondary'}`}
                  onClick={() => { setMode(m); if (m !== 'sequence' && m !== 'pdf') setSequenceChapters([]); }}
                  style={{ fontSize: '11px', padding: '6px' }}
                >
                  {m === 'sequence' ? 'Sequence' : m === 'single' ? 'Single URL' : m === 'custom' ? 'Range' : 'PDF'}
                </button>
              ))}
            </div>

            {mode === 'sequence' && (
              <>
                <div className="form-group">
                  <label className="form-label">Manhwa Index URL</label>
                  <input
                    type="text"
                    className="form-input"
                    placeholder="https://asurascans.com/comics/..."
                    value={scrapeUrl}
                    onChange={e => setScrapeUrl(e.target.value)}
                    onKeyDown={e => e.key === 'Enter' && handleFetchSequence()}
                  />
                </div>
                <div className="btn-row">
                  <button className="btn btn-outline" onClick={() => setScrapeUrl('https://asurascans.com/comics/eternally-regressing-knight-89829cb7/')}>Preset URL</button>
                  <button className="btn btn-primary" onClick={handleFetchSequence} disabled={fetchingSequence}>
                    {fetchingSequence ? 'Fetching...' : 'Fetch Chapters'}
                  </button>
                  <button className="btn btn-success" onClick={handleStart} disabled={isRunning || effectiveSelectedChapters.length === 0}>
                    Generate Selected ({effectiveSelectedChapters.length})
                  </button>
                </div>
              </>
            )}

            {mode === 'single' && (
              <>
                <div className="form-group">
                  <label className="form-label">Manhwa Chapter URL</label>
                  <input
                    type="text"
                    className="form-input"
                    placeholder="https://manhwatop.com/manga/solo-leveling/chapter-165"
                    value={scrapeUrl}
                    onChange={e => setScrapeUrl(e.target.value)}
                    onKeyDown={e => e.key === 'Enter' && handleStart()}
                  />
                </div>
                <div className="btn-row">
                  <button className="btn btn-primary" onClick={handleStart} disabled={isRunning}>Fetch & Start</button>
                </div>
              </>
            )}

            {mode === 'custom' && (
              <>
                <div className="form-group">
                  <label className="form-label">Base Source URL (Optional)</label>
                  <input
                    type="text"
                    className="form-input"
                    placeholder="https://asurascans.com/comics/..."
                    value={scrapeUrl}
                    onChange={e => setScrapeUrl(e.target.value)}
                  />
                </div>
                <div className="form-group" style={{ flexDirection: 'row', gap: '12px' }}>
                  <div style={{ flex: 1 }}>
                    <label className="form-label">Start Ch</label>
                    <input type="number" className="form-input" style={{ width: '100%' }} value={startCh} onChange={e => setStartCh(e.target.value)} />
                  </div>
                  <div style={{ flex: 1 }}>
                    <label className="form-label">End Ch</label>
                    <input type="number" className="form-input" style={{ width: '100%' }} placeholder="Optional" value={endCh} onChange={e => setEndCh(e.target.value)} />
                  </div>
                </div>
                <div className="btn-row">
                  <button className="btn btn-primary" onClick={handleStart} disabled={isRunning}>Generate Range</button>
                </div>
              </>
            )}

            {mode === 'pdf' && (
              <div className="form-group">
                <label className="form-label">Select PDF Source</label>
                <input type="file" accept="application/pdf" className="form-input" onChange={handlePdfUpload} />
                {pdfPath && <div style={{ fontSize: '12px', color: 'var(--accent)', marginTop: '8px' }}>Uploaded: {pdfPath}</div>}
                <div className="btn-row" style={{ marginTop: '12px' }}>
                  <button className="btn btn-primary" onClick={handleStart} disabled={isRunning || !pdfPath}>Generate from PDF</button>
                </div>
              </div>
            )}

            {isRunning && (
              <div className="status-message">
                <svg viewBox="0 0 24 24"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14" /><polyline points="22 4 12 14.01 9 11.01" /></svg>
                Running Stage: {status.stage.toUpperCase()} - {Math.round(status.progress || 0)}%
              </div>
            )}

            {isCompleted && batchChapters.length > 0 && (
              <div className="status-message" style={{ borderColor: 'var(--success)' }}>
                <CheckCircle2 size={16} />
                All {batchChapters.length} chapter(s) complete! Ready to view.
              </div>
            )}
          </div>
        </div>
      </div>

      {showProgressPanel && (
        <div className={`floating-progress ${progressMinimized ? 'minimized' : ''}`}>
          <div className="fp-header" onClick={() => setProgressMinimized(!progressMinimized)}>
            <span className="step-badge">3</span>
            <h2>Recap & Video Generation Progress</h2>
            {progressMinimized && (
              <div style={{ fontSize: '12px', color: 'var(--accent)', marginRight: '16px' }}>
                {isCompleted ? 100 : Math.round(status.progress || 0)}% - {isCompleted ? 'All done' : status.batch_details || status.message || status.stage}
              </div>
            )}
            <ChevronDown className="minimize-icon" size={20} />
          </div>

          <div className="fp-body">
            <div className="progress-master">
              <div className="pm-title">
                <div>
                  {isRunning ? 'Generating Recaps' : isCompleted ? 'Generation Complete' : 'Recap Generation'}{' '}
                  ({batchChapters.length} Chapters) -{' '}
                  <span style={{ color: isCompleted ? 'var(--success)' : isRunning ? 'var(--accent)' : 'var(--muted)' }}>
                    {isCompleted ? 'Completed' : isRunning ? 'Active' : 'Idle'}
                  </span>
                </div>
              </div>
              <div className="pm-track">
                <div className="pm-fill" style={{ width: `${isCompleted ? 100 : status.progress || 0}%` }} />
              </div>
              <div className="pm-desc">
                Total Progress: {isCompleted ? 100 : Math.round(status.progress || 0)}% ({isCompleted ? 'All chapters done' : status.batch_details || status.message || status.stage})
              </div>
            </div>

            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '12px' }}>
              <span style={{ fontSize: '12px', color: 'var(--muted)', fontWeight: 500 }}>
                {showLogs ? 'Detailed Execution Logs' : 'Chapter Progress Cards'}
              </span>
              <button
                className="btn btn-secondary"
                style={{ padding: '4px 10px', fontSize: '11px', flex: 'none' }}
                onClick={() => setShowLogs(!showLogs)}
              >
                {showLogs ? 'Show Cards' : 'Show Logs'}
              </button>
            </div>

            {showLogs ? (
              <div className="fp-log" ref={logRef}>
                {parsedLogs.length === 0 ? (
                  <div className="log-line log-empty">Waiting for logs...</div>
                ) : (
                  parsedLogs.map((entry, i) => (
                    <div key={i} className={`log-line log-${entry.level}`}>
                      <span className="log-dot" />
                      <span className="log-text">{entry.text}</span>
                    </div>
                  ))
                )}
              </div>
            ) : (
              <div className="fp-grid">
                {progressDetails.map(ch => (
                  <div key={ch.num} className={`fp-card ${ch.status === 'processing' || ch.status === 'scraping' ? 'active' : ''}`}>
                    <div className="fp-card-head">
                      Chapter {ch.num}
                      {ch.status === 'completed' && (
                        <div className="checkbox" style={{ background: 'var(--accent)', borderColor: 'var(--accent)' }}>
                          <svg viewBox="0 0 24 24" style={{ display: 'block', stroke: 'var(--bg-dark)' }}>
                            <polyline points="20 6 9 17 4 12" />
                          </svg>
                        </div>
                      )}
                    </div>
                    <div className={`fp-pill ${ch.status}`}>{ch.status.toUpperCase()}</div>
                    <div className="fp-stats">
                      <div className="fp-stat-row">
                        <span className="label">Scraping:</span>
                        <span className="val">{ch.scrapingPct}%</span>
                      </div>
                      <div className="fp-stat-row">
                        <span className="label">AI Summary:</span>
                        <span className="val">{ch.summaryPct}%</span>
                      </div>
                      <div className="fp-stat-row">
                        <span className="label">Video Gen:</span>
                        <span className="val">{ch.videoGenPct}%</span>
                      </div>
                    </div>
                    <div className={ch.status === 'completed' ? 'fp-action-link' : 'fp-status-text'}>
                      {ch.text}
                    </div>
                  </div>
                ))}
                {progressDetails.length === 0 && (
                  <div className="empty-state" style={{ gridColumn: '1 / -1' }}>
                    <p>No chapters in current batch. Select chapters and click "Start Video Generation".</p>
                  </div>
                )}
              </div>
            )}

            <div className="fp-footer">
              <button className="btn btn-danger" onClick={handleCancel} disabled={!isRunning}>Cancel All</button>
              <button className="btn btn-secondary" onClick={() => setShowLogs(!showLogs)}>
                {showLogs ? 'View Cards' : 'View Logs'}
              </button>
              <button
                className="btn btn-primary"
                onClick={handleStart}
                disabled={isRunning || effectiveSelectedChapters.length === 0}
                style={!(isRunning || effectiveSelectedChapters.length === 0) ? { background: 'var(--success)', borderColor: 'var(--success)' } : {}}
              >
                Start Video Generation
              </button>
            </div>
          </div>
        </div>
      )}
    </main>
  );

  const renderDashboard = () => (
    <main className="main">
      <header className="header">
        <h1 className="header-title">Dashboard</h1>
        <div className="header-actions">
          <div className="notifications"><Bell size={20} /><div className="badge-dot" /></div>
        </div>
      </header>
      <div className="content" style={{ flexDirection: 'column', gap: '20px' }}>
        <div className="panel">
          <h3 style={{ marginBottom: '16px', fontSize: '15px' }}>Project Overview</h3>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(200px, 1fr))', gap: '12px' }}>
            {Object.keys(projects).length === 0 ? (
              <div className="empty-state" style={{ gridColumn: '1 / -1' }}><p>No projects yet. Create one in the Create tab.</p></div>
            ) : (
              Object.entries(projects).map(([name, p]) => (
                <div key={name} className={`fp-card ${name === activeProject ? 'active' : ''}`} style={{ cursor: 'pointer' }}
                  onClick={() => { handleSwitchProject(name); setActiveView('create'); }}>
                  <div className="fp-card-head">📁 {name}</div>
                  <div className="fp-stats">
                    <div className="fp-stat-row"><span className="label">Chapters:</span><span className="val">{p.chapters?.length || 0}</span></div>
                  </div>
                  {name === activeProject && <div className="fp-pill active" style={{ marginTop: '8px' }}>ACTIVE</div>}
                </div>
              ))
            )}
          </div>
        </div>
        <div className="panel">
          <h3 style={{ marginBottom: '16px', fontSize: '15px' }}>Recent Activity</h3>
          {status.logs ? (
            <div className="fp-log" style={{ height: '150px' }}>
              {parsedLogs.slice(-30).map((entry, i) => (
                <div key={i} className={`log-line log-${entry.level}`}>
                  <span className="log-dot" /><span className="log-text">{entry.text}</span>
                </div>
              ))}
            </div>
          ) : (
            <div className="empty-state"><p>No recent activity.</p></div>
          )}
        </div>
      </div>
    </main>
  );

  const renderLibrary = () => (
    <main className="main">
      <header className="header">
        <h1 className="header-title">Project Library</h1>
        <div className="header-actions">
          <div className="notifications"><Bell size={20} /><div className="badge-dot" /></div>
        </div>
      </header>
      <div className="content" style={{ flexDirection: 'column', gap: '16px', padding: '24px' }}>
        {Object.keys(projects).length === 0 ? (
          <div className="empty-state"><Search size={40} /><p>No projects found. Go to Create to start a new project.</p></div>
        ) : (
          Object.entries(projects).map(([name, p]) => (
            <div key={name} className="panel" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '16px 20px' }}>
              <div>
                <strong style={{ fontSize: '14px' }}>{name}</strong>
                <div style={{ fontSize: '12px', color: 'var(--muted)', marginTop: '4px' }}>{p.chapters?.length || 0} chapters</div>
              </div>
              <div style={{ display: 'flex', gap: '8px' }}>
                {p.chapters?.length > 0 && <span className="fp-pill completed" style={{ fontSize: '11px' }}>{p.chapters.length} RECAPS</span>}
                <button className="btn btn-primary" style={{ padding: '6px 12px', fontSize: '12px' }}
                  onClick={() => { handleSwitchProject(name); setActiveView('create'); }}>Open</button>
              </div>
            </div>
          ))
        )}
      </div>
    </main>
  );

  const renderHistory = () => (
    <main className="main">
      <header className="header">
        <h1 className="header-title">History</h1>
        <div className="header-actions">
          <div className="notifications"><Bell size={20} /><div className="badge-dot" /></div>
        </div>
      </header>
      <div className="content" style={{ flexDirection: 'column', gap: '16px', padding: '24px' }}>
        {batchChapters.length === 0 && !status.logs ? (
          <div className="empty-state"><History size={40} /><p>No generation history yet. Run a batch to see results here.</p></div>
        ) : (
          <>
            {isCompleted && batchChapters.length > 0 && (
              <div className="panel" style={{ borderLeft: '4px solid var(--success)' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <div>
                    <strong>Last Batch</strong>
                    <div style={{ fontSize: '12px', color: 'var(--muted)', marginTop: '4px' }}>
                      {batchChapters.length} chapter(s) — All completed
                    </div>
                  </div>
                  <CheckCircle2 size={24} style={{ color: 'var(--success)' }} />
                </div>
              </div>
            )}
            <div className="panel">
              <h3 style={{ marginBottom: '12px', fontSize: '14px' }}>Execution Logs</h3>
              <div className="fp-log" style={{ height: '300px' }}>
                {parsedLogs.length === 0 ? (
                  <div className="log-line log-empty">No logs yet.</div>
                ) : (
                  parsedLogs.map((entry, i) => (
                    <div key={i} className={`log-line log-${entry.level}`}>
                      <span className="log-dot" /><span className="log-text">{entry.text}</span>
                    </div>
                  ))
                )}
              </div>
            </div>
          </>
        )}
      </div>
    </main>
  );

  const renderSettings = () => (
    <main className="main">
      <header className="header">
        <h1 className="header-title">Settings</h1>
        <div className="header-actions">
          <div className="notifications"><Bell size={20} /><div className="badge-dot" /></div>
        </div>
      </header>
      <div className="content" style={{ flexDirection: 'column', gap: '16px', padding: '24px' }}>
        <div className="panel">
          <h3 style={{ marginBottom: '12px', fontSize: '14px' }}>Project</h3>
          <div style={{ fontSize: '13px', color: 'var(--muted)' }}>
            Active Project: <strong>{activeProject || 'None'}</strong>
          </div>
        </div>
        <div className="panel">
          <h3 style={{ marginBottom: '12px', fontSize: '14px' }}>Server</h3>
          <div style={{ fontSize: '13px', color: 'var(--muted)' }}>
            Connected to <code>/api/</code> — poll interval: 1.5s
          </div>
        </div>
      </div>
    </main>
  );

  const renderSupport = () => (
    <main className="main">
      <header className="header">
        <h1 className="header-title">Support</h1>
        <div className="header-actions">
          <div className="notifications"><Bell size={20} /><div className="badge-dot" /></div>
        </div>
      </header>
      <div className="content" style={{ flexDirection: 'column', gap: '16px', padding: '24px' }}>
        <div className="panel">
          <h3 style={{ marginBottom: '12px', fontSize: '14px' }}>How to use</h3>
          <ol style={{ fontSize: '13px', color: 'var(--muted)', lineHeight: 2, paddingLeft: '20px' }}>
            <li><strong>Select or create a project</strong> from the toolbar dropdown</li>
            <li><strong>Fetch chapters</strong> by entering a manhwa index URL</li>
            <li><strong>Choose chapters</strong> to generate recaps for</li>
            <li><strong>Click Generate</strong> to start the batch pipeline</li>
            <li>Monitor progress in the <strong>floating progress panel</strong></li>
          </ol>
        </div>
      </div>
    </main>
  );

  return (
    <>
      {renderToasts()}
      {renderSidebar()}
      {/* eslint-disable react-hooks/refs -- ref is only used for scroll in effect */}
      {activeView === 'dashboard' && renderDashboard()}
      {activeView === 'library' && renderLibrary()}
      {activeView === 'create' && renderMainContent()}
      {activeView === 'history' && renderHistory()}
      {activeView === 'settings' && renderSettings()}
      {activeView === 'support' && renderSupport()}
      {/* eslint-enable react-hooks/refs */}
    </>
  );
}

export default App;
