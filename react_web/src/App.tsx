

import React, { useState, useEffect, useRef } from 'react';
import { 
  Search, ChevronDown, Bell, 
  LayoutDashboard, Library, FileVideo, History, Settings, LifeBuoy 
} from 'lucide-react';

interface Project {
  chapters: number[];
}

interface ChapterTask {
  num: number;
  url: string;
}

function App() {
  const [projects, setProjects] = useState<Record<string, Project>>({});
  const [activeProject, setActiveProject] = useState('');
  
  const [status, setStatus] = useState<any>({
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
  
  const logRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    fetchProjects();
    const iv = setInterval(pollStatus, 1500);
    return () => clearInterval(iv);
  }, []);

  useEffect(() => {
    if (logRef.current) {
      logRef.current.scrollTop = logRef.current.scrollHeight;
    }
  }, [status.logs, status.log_content, showLogs]);

  // Auto-show progress panel and set batch chapters if process becomes active
  useEffect(() => {
    if (status.stage !== 'idle' && status.stage !== 'error') {
      setProgressMinimized(false);
    }
  }, [status.stage]);

  // Auto-select chapters in grid when range inputs change (custom/single mode)
  useEffect(() => {
    if (mode === 'custom' || mode === 'single') {
      const s = parseInt(startCh);
      if (!isNaN(s)) {
        const e = parseInt(endCh);
        const end = isNaN(e) ? s : e;
        const nums: number[] = [];
        for (let i = s; i <= end; i++) nums.push(i);
        setSelectedChapters(nums);
      }
    }
  }, [startCh, endCh, mode]);

  const fetchProjects = async () => {
    try {
      const res = await fetch('/api/projects?t=' + Date.now());
      const data = await res.json();
      setProjects(data.projects || {});
      if (data.active_project && !activeProject) setActiveProject(data.active_project);
    } catch (e) {}
  };

  const pollStatus = async () => {
    try {
      const res = await fetch('/api/status');
      const data = await res.json();
      setStatus(data);
    } catch (e) {}
  };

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
        fetchProjects();
      }
    } catch (e) {}
  };

  const handleFetchSequence = async () => {
    if (!scrapeUrl) return alert('Enter URL');
    try {
      const res = await fetch('/api/scrape_sequence', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url: scrapeUrl })
      });
      const data = await res.json();
      if (data.status === 'success') {
        setSequenceChapters(data.chapters || []);
        // Automatically select all fetched chapters by default
        const nums = (data.chapters || []).map((c: any) => c.num);
        setSelectedChapters(nums);
      } else {
        alert('Failed to fetch chapters');
      }
    } catch (e) {
      alert('Error fetching sequence');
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
    } catch (e) {
      alert('PDF upload failed');
    }
  };

  const handleStart = async () => {
    if (!activeProject) return alert('Select project');
    
    let payload: any = { project: activeProject, mode };
    let list: number[] = [];
    
    if (mode === 'sequence') {
      const tasks = sequenceChapters.filter(c => selectedChapters.includes(c.num));
      if (!tasks.length) return alert('Select chapters');
      payload = { ...payload, mode: 'tasks', tasks };
      list = [...selectedChapters].sort((a, b) => a - b);
    } else if (mode === 'single' || mode === 'custom') {
      if (selectedChapters.length === 0) return alert('Select chapters');
      payload = { ...payload, mode: 'custom', chapters: [...selectedChapters].sort((a, b) => a - b) };
      list = [...selectedChapters].sort((a, b) => a - b);
    } else if (mode === 'pdf') {
      if (!pdfPath) return alert('Upload PDF first');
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
    } catch (e) {
      alert('Error starting process');
    }
  };

  const handleCancel = async () => {
    await fetch('/api/cancel', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
  };

  const existingChs = projects[activeProject]?.chapters || [];
  const isRunning = status.stage !== 'idle' && status.stage !== 'error';

  const getGridChapters = () => {
    const existing = (projects[activeProject]?.chapters || []).map(num => ({
      num,
      url: `Local Storage - Chapter ${num}`,
      exists: true
    }));
    
    if (mode === 'sequence') {
      const seqMap = new Map<number, { num: number, url: string, exists: boolean }>();
      
      existing.forEach(ch => {
        seqMap.set(ch.num, ch);
      });
      
      sequenceChapters.forEach(c => {
        seqMap.set(c.num, {
          num: c.num,
          url: c.url,
          exists: existingChs.includes(c.num)
        });
      });
      
      return Array.from(seqMap.values()).sort((a, b) => a.num - b.num);
    } else if (mode === 'single' || mode === 'custom') {
      const s = parseInt(startCh);
      const e = parseInt(endCh);
      
      const seqMap = new Map<number, { num: number, url: string, exists: boolean }>();
      
      existing.forEach(ch => {
        seqMap.set(ch.num, ch);
      });
      
      if (!isNaN(s)) {
        const end = isNaN(e) ? s : e;
        const limit = Math.min(s + 100, end);
        for (let i = s; i <= limit; i++) {
          seqMap.set(i, {
            num: i,
            url: `${scrapeUrl || 'Custom Source'} - Chapter ${i}`,
            exists: existingChs.includes(i)
          });
        }
      }
      
      return Array.from(seqMap.values()).sort((a, b) => a.num - b.num);
    } else {
      const seqMap = new Map<number, { num: number, url: string, exists: boolean }>();
      existing.forEach(ch => {
        seqMap.set(ch.num, ch);
      });
      seqMap.set(1, {
        num: 1,
        url: pdfPath || 'Source PDF',
        exists: existingChs.includes(1)
      });
      return Array.from(seqMap.values()).sort((a, b) => a.num - b.num);
    }
  };

  const getFilteredGridChapters = () => {
    let chs = getGridChapters();
    if (searchQuery) {
      chs = chs.filter(c => c.num.toString().includes(searchQuery));
    }
    if (filterTab === 'selected') {
      chs = chs.filter(c => selectedChapters.includes(c.num));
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
      if (match) {
        currentCh = parseInt(match[1]);
      }
    }
    
    return sorted.map(num => {
      if (num < currentCh) {
        return {
          num,
          status: 'completed' as const,
          scrapingPct: 100,
          summaryPct: 100,
          videoGenPct: 100,
          text: 'Ready'
        };
      } else if (num === currentCh) {
        let scrapingPct = 0;
        let summaryPct = 0;
        let videoGenPct = 0;
        let stepText = 'Initializing...';
        let stepStatus: 'completed' | 'processing' | 'scraping' | 'pending' = 'processing';
        
        const stage = status.stage || '';
        
        if (stage === 'run_scraper') {
          stepStatus = 'scraping' as const;
          scrapingPct = Math.min(100, (status.progress || 0) * 4);
        } else if (stage === 'run_extractor') {
          stepStatus = 'processing' as const;
          scrapingPct = 100;
          summaryPct = Math.min(100, (status.progress - 15) * 5); 
        } else if (stage === 'run_scriptwriter' || stage === 'run_voice') {
          stepStatus = 'processing' as const;
          scrapingPct = 100;
          summaryPct = 100;
          videoGenPct = Math.min(100, (status.progress - 45) * 4); 
        } else if (stage === 'run_compiler' || stage === 'run_thumbnail') {
          stepStatus = 'processing' as const;
          scrapingPct = 100;
          summaryPct = 100;
          videoGenPct = status.progress || 70;
        } else if (stage === 'chapter_complete' || stage === 'idle') {
          stepStatus = 'completed' as const;
          scrapingPct = 100;
          summaryPct = 100;
          videoGenPct = 100;
        } else {
          const prog = status.progress || 0;
          if (prog < 25) {
            stepStatus = 'scraping' as const;
            scrapingPct = Math.min(100, prog * 4);
          } else if (prog < 70) {
            scrapingPct = 100;
            summaryPct = Math.min(100, (prog - 25) * 2.2);
          } else {
            scrapingPct = 100;
            summaryPct = 100;
            videoGenPct = prog;
          }
        }
        
        stepText = status.message || status.stage;
        
        return {
          num,
          status: stepStatus,
          scrapingPct: Math.round(scrapingPct),
          summaryPct: Math.round(summaryPct),
          videoGenPct: Math.round(videoGenPct),
          text: stepText
        };
      } else {
        return {
          num,
          status: 'pending' as const,
          scrapingPct: 0,
          summaryPct: 0,
          videoGenPct: 0,
          text: 'Queued'
        };
      }
    });
  };

  const filteredGridChs = getFilteredGridChapters();

  return (
    <>
      {/* Sidebar */}
      <aside className="sidebar">
        <div className="brand">
          <svg viewBox="0 0 24 24">
            <path d="M12 2L2 7l10 5 10-5-10-5zM2 17l10 5 10-5M2 12l10 5 10-5" stroke="currentColor" strokeWidth="2" fill="none" strokeLinejoin="round"/>
          </svg>
          RECAP <span>AI</span>
        </div>
        
        <nav className="nav-group">
          <a className="nav-item">
            <LayoutDashboard size={18} /> Dashboard
          </a>
          <a className="nav-item">
            <Library size={18} /> Project Library
          </a>
          <a className="nav-item active">
            <FileVideo size={18} /> Create Recap
          </a>
          <a className="nav-item">
            <History size={18} /> History
          </a>
        </nav>
        
        <nav className="nav-group mt-auto">
          <a className="nav-item">
            <Settings size={18} /> Settings
          </a>
          <a className="nav-item">
            <LifeBuoy size={18} /> Support
          </a>
        </nav>
      </aside>

      {/* Main Content */}
      <main className="main">
        {/* Header */}
        <header className="header">
          <h1 className="header-title">AI Manhwa Recap Generator</h1>
          <div className="header-actions">
            <div className="search-box">
              <Search size={16} />
              <input type="text" placeholder="Search" />
            </div>
            <div className="notifications">
              <Bell size={20} />
              <div className="badge-dot"></div>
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

        {/* Scrollable Area */}
        <div className="content">
          
          {/* Toolbar */}
          <div className="toolbar">
            <div className="project-select">
              <img src="https://images.unsplash.com/photo-1578632767115-351597cf2477?auto=format&fit=crop&q=80&w=100&h=100" className="project-thumb" alt="Thumb" />
              <div className="project-meta">
                <div className="project-title">{activeProject || 'Select Project'}</div>
                <div className="project-status">
                  {activeProject ? `Ongoing ` : 'No Project Selected'}
                  {activeProject && <span>• {existingChs.length} ch</span>}
                </div>
              </div>
              <ChevronDown className="dropdown-icon" size={16} style={{marginLeft: 'auto'}} />
              <select value={activeProject} onChange={e => {
                const val = e.target.value;
                if (val === '__new__') {
                  const name = prompt('Enter new project name:');
                  if (name) {
                    const cleanName = name.trim().toLowerCase().replace(/\s+/g, '-');
                    setActiveProject(cleanName);
                    handleSwitchProject(cleanName);
                  }
                } else {
                  setActiveProject(val);
                  handleSwitchProject(val);
                }
              }}>
                <option value="">-- Select Project --</option>
                {Object.keys(projects).map(p => (
                  <option key={p} value={p}>{p}</option>
                ))}
                <option value="__new__">+ Create New Project...</option>
              </select>
            </div>
            
            <div className="search-box" style={{background: 'var(--surface)'}}>
              <Search size={16} />
              <input 
                type="text" 
                placeholder="Search Chapter #" 
                value={searchQuery}
                onChange={e => setSearchQuery(e.target.value)}
              />
            </div>
            
            <div className="filter-tabs" style={{marginLeft: 'auto'}}>
              <button className={`filter-tab ${filterTab === 'all' ? 'active' : ''}`} onClick={() => setFilterTab('all')}>All Chapters</button>
              <button className={`filter-tab ${filterTab === 'selected' ? 'active' : ''}`} onClick={() => setFilterTab('selected')}>Selected</button>
              <button className={`filter-tab ${filterTab === 'generated' ? 'active' : ''}`} onClick={() => setFilterTab('generated')}>Generated</button>
            </div>
          </div>

          {/* Left Column (Grid) */}
          <div className="left-col">
            <div className="section-title">
              <h2><span className="step-badge">1</span> Select Chapters (Grid Selection)</h2>
              <div style={{display: 'flex', gap: '8px', alignItems: 'center'}}>
                <span className="section-meta">
                  {selectedChapters.length} Chapters Selected
                </span>
                {mode === 'sequence' && (
                  <>
                    <button className="btn btn-secondary" style={{padding: '4px 10px', fontSize: '11px'}} onClick={selectUnprocessed}>Select Unprocessed</button>
                    <button className="btn btn-secondary" style={{padding: '4px 10px', fontSize: '11px'}} onClick={() => setSelectedChapters([])}>Clear All</button>
                  </>
                )}
              </div>
            </div>

            <div className="chapters-grid">
              {filteredGridChs.map(c => {
                const selected = selectedChapters.includes(c.num);
                return (
                  <div 
                    key={c.num} 
                    className={`chapter-card ${selected ? 'selected' : ''}`}
                    onClick={() => toggleChapter(c.num)}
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
                      <img src={`https://images.unsplash.com/photo-1607604276583-eef5d076aa5f?auto=format&fit=crop&q=80&w=300&h=150&sig=${c.num}`} alt={`Ch ${c.num}`} />
                      {c.exists && <div className="card-pill ready">Recap Ready</div>}
                      {!c.exists && selected && <div className="card-pill selected">Selected</div>}
                    </div>
                    <div className="card-details">
                      <div className="title-row">Titles: <span>{activeProject || 'Solo Leveling'}</span></div>
                      <div className="date-row">Date: Aug 12, 2021</div>
                    </div>
                  </div>
                );
              })}
              {filteredGridChs.length === 0 && (
                <div style={{color: 'var(--muted)', padding: '40px', gridColumn: '1 / -1', textAlign: 'center', background: 'var(--bg-dark)', borderRadius: '8px', border: '1px dashed var(--border)'}}>
                  No chapters found. Enter source URL or select another filter.
                </div>
              )}
            </div>
          </div>

          {/* Right Column (Forms) */}
          <div className="right-col">
            <div className="section-title">
              <h2><span className="step-badge">2</span> Input Source URL & Scrape</h2>
            </div>

            <div className="panel">
              {/* Mode Select Buttons */}
              <div className="btn-row" style={{marginBottom: '20px'}}>
                <button className={`btn ${mode === 'sequence' ? 'btn-primary' : 'btn-secondary'}`} onClick={() => setMode('sequence')} style={{fontSize: '11px', padding: '6px'}}>Sequence</button>
                <button className={`btn ${mode === 'single' ? 'btn-primary' : 'btn-secondary'}`} onClick={() => setMode('single')} style={{fontSize: '11px', padding: '6px'}}>Single URL</button>
                <button className={`btn ${mode === 'custom' ? 'btn-primary' : 'btn-secondary'}`} onClick={() => setMode('custom')} style={{fontSize: '11px', padding: '6px'}}>Range</button>
                <button className={`btn ${mode === 'pdf' ? 'btn-primary' : 'btn-secondary'}`} onClick={() => setMode('pdf')} style={{fontSize: '11px', padding: '6px'}}>PDF</button>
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
                    />
                  </div>
                  <div className="btn-row">
                    <button className="btn btn-outline" onClick={() => setScrapeUrl('https://asurascans.com/comics/eternally-regressing-knight-89829cb7/')}>Preset URL</button>
                    <button className="btn btn-primary" onClick={handleFetchSequence}>Fetch Chapters</button>
                    <button className="btn btn-success" onClick={handleStart} disabled={isRunning || selectedChapters.length === 0}>
                      Generate Selected ({selectedChapters.length})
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
                  <div className="form-group" style={{flexDirection: 'row', gap: '12px'}}>
                    <div style={{flex: 1}}>
                      <label className="form-label">Start Ch</label>
                      <input 
                        type="number" 
                        className="form-input" 
                        style={{width: '100%'}}
                        value={startCh} 
                        onChange={e => setStartCh(e.target.value)}
                      />
                    </div>
                    <div style={{flex: 1}}>
                      <label className="form-label">End Ch</label>
                      <input 
                        type="number" 
                        className="form-input" 
                        style={{width: '100%'}}
                        placeholder="Optional"
                        value={endCh} 
                        onChange={e => setEndCh(e.target.value)}
                      />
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
                  {pdfPath && <div style={{fontSize: '12px', color: 'var(--accent)', marginTop: '8px'}}>Uploaded: {pdfPath}</div>}
                  <div className="btn-row" style={{marginTop: '12px'}}>
                    <button className="btn btn-primary" onClick={handleStart} disabled={isRunning || !pdfPath}>Generate from PDF</button>
                  </div>
                </div>
              )}

              {isRunning && (
                <div className="status-message" style={{marginTop: '20px'}}>
                  <svg viewBox="0 0 24 24"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/></svg>
                  Running Stage: {status.stage.toUpperCase()} - {Math.round(status.progress || 0)}%
                </div>
              )}
            </div>
          </div>

        </div>

        {/* Floating Progress Panel */}
        {(isRunning || status.log_content || status.logs || batchChapters.length > 0) && (
          <div className={`floating-progress ${progressMinimized ? 'minimized' : ''}`}>
            <div className="fp-header" onClick={() => setProgressMinimized(!progressMinimized)}>
              <span className="step-badge">3</span> 
              <h2>Recap & Video Generation Progress</h2>
              {progressMinimized && (
                <div style={{fontSize: '12px', color: 'var(--accent)', marginRight: '16px'}}>
                  {Math.round(status.progress || 0)}% - {status.batch_details || status.message || status.stage}
                </div>
              )}
              <ChevronDown className="minimize-icon" size={20} />
            </div>
            
            <div className="fp-body">
              <div className="progress-master">
                <div className="pm-title">
                  <div>
                    {isRunning ? 'Generating Recaps' : 'Recap Generation'}{' '}
                    ({batchChapters.length} Chapters) -{' '}
                    <span style={{color: isRunning ? 'var(--accent)' : 'var(--muted)'}}>{isRunning ? 'Active' : 'Idle'}</span>
                  </div>
                </div>
                <div className="pm-track">
                  <div className="pm-fill" style={{width: `${status.progress || 0}%`}}></div>
                </div>
                <div className="pm-desc">
                  Total Progress: {Math.round(status.progress || 0)}% ({status.batch_details || status.message || status.stage})
                </div>
              </div>

              {/* Toggle to show Logs instead of Cards */}
              <div style={{display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '12px'}}>
                <span style={{fontSize: '12px', color: 'var(--muted)', fontWeight: 500}}>
                  {showLogs ? 'Detailed Execution Logs' : 'Chapter Progress Cards'}
                </span>
                <button 
                  className="btn btn-secondary" 
                  style={{padding: '4px 10px', fontSize: '11px', flex: 'none'}}
                  onClick={() => setShowLogs(!showLogs)}
                >
                  {showLogs ? 'Show Cards' : 'Show Logs'}
                </button>
              </div>

              {showLogs ? (
                <div className="fp-log" ref={logRef}>
                  {status.logs || status.log_content || 'Waiting for logs...'}
                </div>
              ) : (
                <div className="fp-grid">
                  {getChapterProgressDetails().map(ch => (
                    <div key={ch.num} className={`fp-card ${ch.status === 'processing' || ch.status === 'scraping' ? 'active' : ''}`} style={ch.status === 'processing' ? {borderColor: 'var(--warning)'} : {}}>
                      <div className="fp-card-head">
                        Chapter {ch.num}
                        {ch.status === 'completed' && (
                          <div className="checkbox" style={{background: 'var(--accent)', borderColor: 'var(--accent)'}}>
                            <svg viewBox="0 0 24 24" style={{display: 'block', stroke: 'var(--bg-dark)'}}>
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
                          <span className="val">{ch.videoGenPct}%{ch.status === 'completed' && ' - Ready'}</span>
                        </div>
                      </div>
                      <div className={ch.status === 'completed' ? 'fp-action-link' : 'fp-status-text'}>
                        {ch.text}
                      </div>
                    </div>
                  ))}
                  {getChapterProgressDetails().length === 0 && (
                    <div style={{color: 'var(--muted)', padding: '20px', gridColumn: '1 / -1', textAlign: 'center', background: 'var(--surface)', borderRadius: '8px'}}>
                      No chapters in current batch. Select chapters and click "Start Video Generation".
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
                  disabled={isRunning || selectedChapters.length === 0}
                  style={!(isRunning || selectedChapters.length === 0) ? {background: 'var(--success)', borderColor: 'var(--success)'} : {}}
                >
                  Start Video Generation
                </button>
              </div>
            </div>
          </div>
        )}

      </main>
    </>
  );
}

export default App;
