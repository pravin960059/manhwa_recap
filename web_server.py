import os
import sys
import json
import threading
import subprocess
import glob
import shutil
import re
from http.server import SimpleHTTPRequestHandler, HTTPServer

PORT = 8000

# ─────────────────────────────────────────────────────────────────
# Global State
# ─────────────────────────────────────────────────────────────────
STATUS = {
    'stage': 'idle',
    'progress': 0,
    'message': 'System is ready',
    'logs': 'System initialized.\n'
}
CURRENT_PROCESS = None
STATE_LOCK = threading.Lock()

# ─────────────────────────────────────────────────────────────────
# Project helpers
# ─────────────────────────────────────────────────────────────────
def get_active_project_dir():
    """Returns the workspace directory for the active project+chapter."""
    config = load_settings()
    project = config.get("active_project", "default")
    chapter = config.get("active_chapter", 1)
    # Sanitize project name for filesystem
    safe_name = re.sub(r'[<>:"/\\|?*]', '_', str(project)).strip()
    path = os.path.join("workspace", "projects", safe_name, f"chapter_{chapter}")
    os.makedirs(os.path.join(path, "panels"), exist_ok=True)
    os.makedirs(os.path.join(path, "scraped"), exist_ok=True)
    return path

def get_project_panels_dir():
    return os.path.join(get_active_project_dir(), "panels")

def get_project_metadata_path():
    return os.path.join(get_active_project_dir(), "panel_metadata.json")

def get_project_output_path():
    config = load_settings()
    project = config.get("active_project", "default")
    chapter = config.get("active_chapter", 1)
    safe_name = re.sub(r'[<>:"/\\|?*]', '_', str(project)).strip()
    out_dir = os.path.join("workspace", "projects", safe_name, f"chapter_{chapter}")
    os.makedirs(out_dir, exist_ok=True)
    return os.path.join(out_dir, "final_video.mp4")

def load_settings():
    config_path = 'config/settings.json'
    if os.path.exists(config_path):
        try:
            with open(config_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            pass
    return {}

def save_settings(data):
    config_path = 'config/settings.json'
    config = load_settings()
    config.update(data)
    with open(config_path, 'w', encoding='utf-8') as f:
        json.dump(config, f, indent=2)

MAX_LOG_LINES = 2000

def log_message(msg):
    with STATE_LOCK:
        STATUS['logs'] += msg + '\n'
        lines = STATUS['logs'].count('\n')
        if lines > MAX_LOG_LINES:
            idx = STATUS['logs'].index('\n', 0)
            STATUS['logs'] = STATUS['logs'][idx+1:]
    print(msg)

# ─────────────────────────────────────────────────────────────────
# Subprocess and verification helpers
# ─────────────────────────────────────────────────────────────────
def run_agent_subprocess(cmd_args, stage_name, success_message):
    global CURRENT_PROCESS
    with STATE_LOCK:
        STATUS['stage'] = stage_name
        STATUS['progress'] = 0
        STATUS['message'] = f"Running {stage_name}..."
        STATUS['logs'] += f"\n--- STARTING STAGE: {stage_name.upper()} ---\n"

    try:
        env = os.environ.copy()
        env['PYTHONUNBUFFERED'] = '1'
        project_root = os.path.abspath('.')
        existing_pp = env.get('PYTHONPATH', '')
        if existing_pp:
            env['PYTHONPATH'] = project_root + os.pathsep + existing_pp
        else:
            env['PYTHONPATH'] = project_root

        if sys.platform == 'win32':
            try:
                import site
                paths = site.getsitepackages()
                try:
                    paths.append(site.getusersitepackages())
                except AttributeError:
                    pass
                for p in paths:
                    cublas = os.path.join(p, 'nvidia', 'cublas', 'bin')
                    cudnn = os.path.join(p, 'nvidia', 'cudnn', 'bin')
                    if os.path.exists(cublas):
                        env['PATH'] = cublas + os.pathsep + env.get('PATH', '')
                    if os.path.exists(cudnn):
                        env['PATH'] = cudnn + os.pathsep + env.get('PATH', '')
            except Exception as e:
                log_message(f"[SERVER] Warning: Failed to inject CUDA DLL paths: {e}")

        p = subprocess.Popen(
            [sys.executable, '-u'] + cmd_args,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            env=env,
            cwd=project_root,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == 'nt' else 0
        )
        CURRENT_PROCESS = p

        while True:
            line = p.stdout.readline()
            if not line and p.poll() is not None:
                break
            if line:
                with STATE_LOCK:
                    STATUS['logs'] += line
                if '%' in line:
                    try:
                        parts = line.split('%')
                        pct_part = parts[0].split()[-1]
                        pct = int(pct_part.strip())
                        with STATE_LOCK:
                            STATUS['progress'] = pct
                    except Exception:
                        pass

        rc = p.wait()
        CURRENT_PROCESS = None

        with STATE_LOCK:
            if rc == 0:
                STATUS['progress'] = 100
                STATUS['stage'] = 'idle'
                STATUS['message'] = success_message
                STATUS['logs'] += f"\n--- SUCCESS: {success_message.upper()} ---\n"
            elif rc in (-15, 15, 1): # process killed/cancelled
                if STATUS['stage'] == 'idle':
                    pass
                else:
                    STATUS['stage'] = 'error'
                    STATUS['message'] = f"Stage {stage_name} exited with status {rc}"
                    STATUS['logs'] += f"\n--- ERROR: Exited with code {rc} ---\n"
            else:
                STATUS['stage'] = 'error'
                STATUS['message'] = f"Stage {stage_name} failed (exit code {rc})"
                STATUS['logs'] += f"\n--- ERROR: Failed with exit code {rc} ---\n"

    except Exception as e:
        CURRENT_PROCESS = None
        with STATE_LOCK:
            STATUS['stage'] = 'error'
            STATUS['message'] = f"Runtime Exception: {str(e)}"
            STATUS['logs'] += f"\n--- EXCEPTION: {str(e)} ---\n"

def is_textbox_or_noise(image_path):
    try:
        from PIL import Image, ImageStat
        img = Image.open(image_path).convert('RGB')
        width, height = img.size
        if height < 160:
            return True
        resized = img.resize((50, 50))
        colors = resized.getcolors(maxcolors=2500)
        num_colors = len(colors) if colors else 2500
        stat = ImageStat.Stat(img)
        stddev = stat.stddev
        is_grayscale = (abs(stddev[0] - stddev[1]) < 1.5) and (abs(stddev[1] - stddev[2]) < 1.5)
        if is_grayscale and num_colors < 350:
            return True
        if num_colors < 250:
            return True
        return False
    except Exception:
        return False

def get_panels_metadata(project_dir=None):
    if project_dir is None:
        project_dir = get_active_project_dir()
    
    metadata_path = os.path.join(project_dir, 'panel_metadata.json')
    if not os.path.exists(metadata_path):
        legacy_path = 'workspace/panel_metadata.json'
        if os.path.exists(legacy_path):
            shutil.copy2(legacy_path, metadata_path)
            
    if os.path.exists(metadata_path):
        try:
            with open(metadata_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            pass
            
    panels_dir = os.path.join(project_dir, 'panels')
    if not os.path.exists(panels_dir):
        panels_dir = 'workspace/panels'
        
    panel_files = sorted(glob.glob(os.path.join(panels_dir, 'panel_*.png')))
    ocr_data = {}
    ocr_path = os.path.join(project_dir, 'ocr_raw.txt')
    if not os.path.exists(ocr_path):
        ocr_path = 'workspace/ocr_raw.txt'
        
    if os.path.exists(ocr_path):
        try:
            with open(ocr_path, 'r', encoding='utf-8') as f:
                lines = f.readlines()
            for line in lines:
                if not line.startswith('[PANEL '):
                    continue
                parts = line.split(']', 1)
                p_num = int(parts[0].replace('[PANEL ', '').strip())
                text = parts[1].strip()
                speaker = 'Narrator'
                if ':' in text and not text.startswith('http'):
                    sp, tx = text.split(':', 1)
                    if len(sp.strip()) < 20:
                        speaker = sp.strip()
                        text = tx.strip()
                ocr_data[p_num] = {'text': text, 'speaker': speaker}
        except Exception:
            pass
            
    panels = []
    promo_words = ['discord', 'scan', 'recruit', 'patreon', 'translation', 'credits', 
                   'support us', 'subscribe', 'mangaeko', 'mgeko', 'chapter', 'staff', 
                   'flamescans', 'reaperscans', 'asurascans', 'luminous', 'voidscans', 
                   'comikey', 'webtoon', 'kakaopage', 'translate', 'proofreader', 
                   'cleaner', 'redrawer', 'typesetter']
                   
    for i, path in enumerate(panel_files, start=1):
        filename = os.path.basename(path)
        ocr_text = ocr_data.get(i, {}).get('text', '')
        speaker = ocr_data.get(i, {}).get('speaker', 'Narrator')
        included = True
        if any(w in ocr_text.lower() for w in promo_words):
            included = False
        elif is_textbox_or_noise(path):
            included = False
            
        panels.append({
            'id': i,
            'filename': filename,
            'ocr_text': ocr_text,
            'speaker': speaker,
            'included': included,
            'visual_effect': '',
            'duration_override': None
        })
        
    try:
        with open(metadata_path, 'w', encoding='utf-8') as f:
            json.dump(panels, f, indent=2)
    except Exception:
        pass
        
    return panels

# ─────────────────────────────────────────────────────────────────
# Request Handler
# ─────────────────────────────────────────────────────────────────
class RecapRequestHandler(SimpleHTTPRequestHandler):
    def send_json(self, data, status=200):
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Access-Control-Allow-Origin', 'http://localhost:8000')
        self.end_headers()
        self.wfile.write(json.dumps(data).encode('utf-8'))

    def do_GET(self):
        path = self.path.split('?')[0]

        if path == '/api/status':
            state_path = 'workspace/orchestrator_state.json'
            if os.path.exists(state_path):
                try:
                    with open(state_path, 'r', encoding='utf-8') as f:
                        ostate = json.load(f)
                    with STATE_LOCK:
                        STATUS.update(ostate)
                except Exception:
                    pass
            self.send_json(STATUS)
            return

        elif path == '/api/config':
            self.send_json(load_settings())
            return

        elif path == '/api/panels':
            self.send_json(get_panels_metadata())
            return

        elif path == '/api/projects':
            config = load_settings()
            projects_root = 'workspace/projects'
            projects = {}
            if os.path.exists(projects_root):
                for proj in os.listdir(projects_root):
                    proj_path = os.path.join(projects_root, proj)
                    if not os.path.isdir(proj_path):
                        continue
                    chapters = []
                    for ch in os.listdir(proj_path):
                        if not ch.startswith('chapter_'):
                            continue
                        if os.path.isdir(os.path.join(proj_path, ch)):
                            num = ch.replace('chapter_', '').strip()
                            try:
                                chapters.append(int(num))
                            except Exception:
                                pass
                    projects[proj] = {'chapters': sorted(chapters)}
            for k, v in config.get('projects', {}).items():
                if k in projects:
                    projects[k] = v
            
            self.send_json({
                'projects': projects,
                'active_project': config.get('active_project', 'default'),
                'active_chapter': config.get('active_chapter', 1)
            })
            return

        elif path == '/api/thinking_log':
            thinking_path = os.path.join(get_active_project_dir(), 'thinking.log')
            if not os.path.exists(thinking_path):
                thinking_path = 'workspace/thinking.log'
            if os.path.exists(thinking_path):
                try:
                    with open(thinking_path, 'r', encoding='utf-8') as f:
                        log_content = f.read()
                    self.send_json({'thinking_log': log_content})
                    return
                except Exception as e:
                    self.send_json({'thinking_log': f"Error loading thinking log: {str(e)}"})
                    return
            else:
                self.send_json({'thinking_log': 'No thinking process logged yet. Generate a script to start.'})
                return

        elif path == '/api/scraped_pages':
            scraped_dir = os.path.join(get_active_project_dir(), 'scraped')
            if not os.path.exists(scraped_dir):
                scraped_dir = 'workspace/scraped'
            pages = []
            if os.path.exists(scraped_dir):
                valid_extensions = ('*.png', '*.jpg', '*.jpeg', '*.webp', '*.PNG', '*.JPG', '*.JPEG', '*.WEBP')
                for ext in valid_extensions:
                    pages.extend(glob.glob(os.path.join(scraped_dir, ext)))
                pages = sorted(list(set(os.path.basename(p) for p in pages)))
            self.send_json(pages)
            return

        elif path == '/api/load_script':
            script_path = os.path.join(get_active_project_dir(), 'final_script.txt')
            if not os.path.exists(script_path):
                script_path = 'workspace/final_script.txt'
            if os.path.exists(script_path):
                try:
                    with open(script_path, 'r', encoding='utf-8') as f:
                        self.send_json({'script': f.read()})
                    return
                except Exception as e:
                    self.send_json({'error': str(e)}, 500)
                    return
            else:
                self.send_json({'script': ''})
                return

        elif path == '/api/music_library':
            config = load_settings()
            music_lib = config.get('music_library', {})
            music_dir = 'input/music'
            available = []
            if os.path.exists(music_dir):
                for ext in ('*.mp3', '*.wav', '*.ogg', '*.flac'):
                    available.extend(glob.glob(os.path.join(music_dir, ext)))
            available = sorted([os.path.basename(p) for p in available])
            self.send_json({'library': music_lib, 'available': available})
            return

        elif path.startswith('/api/project_video'):
            from urllib.parse import parse_qs, urlparse
            parsed = urlparse(self.path)
            params = parse_qs(parsed.query)
            project = params.get('project', ['default'])[0]
            chapter = params.get('chapter', [None])[0]
            safe_name = re.sub(r'[<>:"/\\|?*]', '_', str(project)).strip()
            
            if chapter == 'full' or chapter is None:
                video_path = os.path.join('workspace', 'projects', safe_name, f"{safe_name}_full_recap.mp4")
            else:
                video_path = os.path.join('workspace', 'projects', safe_name, f"chapter_{chapter}", 'final_video.mp4')
                
            if not os.path.exists(video_path):
                video_path = 'output/final_video.mp4'
                
            if os.path.exists(video_path):
                file_size = os.path.getsize(video_path)
                range_header = self.headers.get('Range')
                
                if range_header:
                    match = re.match(r'bytes=(\d+)-(\d*)', range_header)
                    if match:
                        start = int(match.group(1))
                        end_str = match.group(2)
                        end = int(end_str) if end_str else file_size - 1
                        
                        if start >= file_size:
                            self.send_response(416)
                            self.send_header('Content-Range', f'bytes */{file_size}')
                            self.send_header('Access-Control-Allow-Origin', 'http://localhost:8000')
                            self.end_headers()
                            return
                            
                        if end >= file_size:
                            end = file_size - 1
                            
                        chunk_size = end - start + 1
                        self.send_response(206)
                        self.send_header('Content-Type', 'video/mp4')
                        self.send_header('Accept-Ranges', 'bytes')
                        self.send_header('Content-Range', f'bytes {start}-{end}/{file_size}')
                        self.send_header('Content-Length', str(chunk_size))
                        self.send_header('Access-Control-Allow-Origin', 'http://localhost:8000')
                        self.end_headers()
                        
                        with open(video_path, 'rb') as f:
                            f.seek(start)
                            bytes_to_send = chunk_size
                            while bytes_to_send > 0:
                                chunk = f.read(min(bytes_to_send, 65536))
                                if not chunk:
                                    break
                                self.wfile.write(chunk)
                                bytes_to_send -= len(chunk)
                        return
                
                # Default behavior: Serve whole file (Range not requested or parsed incorrectly)
                self.send_response(200)
                self.send_header('Content-Type', 'video/mp4')
                self.send_header('Accept-Ranges', 'bytes')
                self.send_header('Content-Length', str(file_size))
                self.send_header('Access-Control-Allow-Origin', 'http://localhost:8000')
                self.end_headers()
                with open(video_path, 'rb') as f:
                    shutil.copyfileobj(f, self.wfile)
                return
            else:
                self.send_json({'error': 'No video found'}, 404)
                return

        elif path == '/' or path == '/index.html':
            # Try React build first, fallback to old web/
            react_dist = os.path.join(os.path.dirname(__file__), 'react_web', 'dist', 'index.html')
            if os.path.exists(react_dist):
                self.path = '/react_web/dist/index.html'
            else:
                web_index = os.path.join(os.path.dirname(__file__), 'web', 'index.html')
                if os.path.exists(web_index):
                    self.path = '/web/index.html'
                else:
                    self.send_error(404, 'No frontend found')
                    return
            super().do_GET()
            return

        elif path.startswith('/panels/'):
            filename = path.split('/')[-1]
            proj_panels = get_project_panels_dir()
            panel_path = os.path.join(proj_panels, filename)
            allowed_root = os.path.abspath(proj_panels)
            panel_path = os.path.abspath(panel_path)
            if not panel_path.startswith(allowed_root + os.sep):
                alt_path = os.path.join('workspace', 'panels', filename)
                alt_root = os.path.abspath('workspace/panels')
                alt_path = os.path.abspath(alt_path)
                if alt_path.startswith(alt_root + os.sep) and os.path.isfile(alt_path):
                    panel_path = alt_path
                else:
                    self.send_json({'error': 'Access denied'}, 403)
                    return
            self.path = '/' + panel_path.replace('\\', '/')
            super().do_GET()
            return

        elif path.startswith('/scraped/'):
            filename = path.split('/')[-1]
            scraped_dir = os.path.join(get_active_project_dir(), 'scraped')
            scraped_path = os.path.join(scraped_dir, filename)
            if not os.path.exists(scraped_path):
                scraped_path = os.path.join('workspace', 'scraped', filename)
            self.path = '/' + scraped_path.replace('\\', '/')
            super().do_GET()
            return

        elif path.startswith('/music/'):
            filename = self.path.split('/')[-1]
            self.path = f'/input/music/{filename}'
            super().do_GET()
            return

        elif path.startswith('/assets/'):
            # Serve React build assets
            filename = path.split('/')[-1]
            react_assets = os.path.join(os.path.dirname(__file__), 'react_web', 'dist', 'assets')
            asset_path = os.path.join(react_assets, filename)
            if os.path.exists(asset_path):
                self.path = '/react_web/dist/assets/' + filename
            else:
                self.send_error(404, 'Asset not found')
                return
            super().do_GET()
            return

        elif path.startswith('/favicon.svg') or path.startswith('/icons.svg'):
            # Serve React build static files
            static_file = os.path.join(os.path.dirname(__file__), 'react_web', 'dist', path.lstrip('/'))
            if os.path.exists(static_file):
                self.path = '/react_web/dist/' + path.lstrip('/')
            else:
                self.send_error(404, 'File not found')
                return
            super().do_GET()
            return

        else:
            clean_path = self.path.split('?')[0].lstrip('/')
            web_file_path = os.path.join('web', clean_path)
            if os.path.exists(web_file_path) and not os.path.isdir(web_file_path):
                self.path = '/web/' + clean_path
            elif os.path.exists(os.path.join('web', 'index.html')):
                self.path = '/web/index.html'
            super().do_GET()
            return

    def do_POST(self):
        path = self.path.split('?')[0]
        content_length = int(self.headers.get('Content-Length', 0))
        raw_body = self.rfile.read(content_length)

        if path == '/api/switch_project':
            data = json.loads(raw_body.decode('utf-8'))
            project = data.get('project', 'default').strip()
            chapter = int(data.get('chapter', 1))

            config = load_settings()
            if 'projects' not in config:
                config['projects'] = {}
            if project not in config['projects']:
                from datetime import datetime
                config['projects'][project] = {
                    'chapters': [],
                    'created_at': datetime.now().isoformat()
                }
            if chapter not in config['projects'][project].get('chapters', []):
                config['projects'][project].setdefault('chapters', []).append(chapter)

            config['active_project'] = project
            config['active_chapter'] = chapter

            import re
            safe_name = re.sub(r'[<>:"/\\|?*]', '_', str(project)).strip()
            proj_dir = os.path.join('workspace', 'projects', safe_name, f"chapter_{chapter}").replace('\\', '/')
            os.makedirs(proj_dir, exist_ok=True)
            for sub in ('panels', 'scraped'):
                os.makedirs(os.path.join(proj_dir, sub), exist_ok=True)

            config['active_project_dir'] = proj_dir

            with open('config/settings.json', 'w') as f:
                json.dump(config, f, indent=2)

            self.send_json({'success': True, 'project_dir': proj_dir})
            return

        elif path == '/api/delete_project':
            data = json.loads(raw_body.decode('utf-8'))
            project = data.get('project', '').strip()
            chapter = data.get('chapter', None)

            config = load_settings()
            if chapter is not None:
                ch_dir = os.path.join('workspace', 'projects', project, f"chapter_{chapter}")
                if os.path.exists(ch_dir):
                    shutil.rmtree(ch_dir)
                if project in config.get('projects', {}):
                    chapters = config['projects'][project].get('chapters', [])
                    chapters = [c for c in chapters if int(c) != int(chapter)]
                    config['projects'][project]['chapters'] = chapters
            else:
                proj_dir = os.path.join('workspace', 'projects', project)
                if os.path.exists(proj_dir):
                    shutil.rmtree(proj_dir)
                config.get('projects', {}).pop(project, None)

            with open('config/settings.json', 'w') as f:
                json.dump(config, f, indent=2)

            self.send_json({'success': True})
            return

        elif path == '/api/clear_data':
            workspace_dir = 'workspace'
            if os.path.exists(workspace_dir):
                for item in os.listdir(workspace_dir):
                    item_path = os.path.join(workspace_dir, item)
                    try:
                        if os.path.isdir(item_path):
                            shutil.rmtree(item_path)
                        else:
                            os.remove(item_path)
                    except Exception as e:
                        log_message(f"[SERVER] Failed to delete {item_path}: {e}")

            for sub in ('panels', 'scraped', 'projects'):
                os.makedirs(os.path.join(workspace_dir, sub), exist_ok=True)

            config = load_settings()
            config['active_project'] = 'default'
            config['active_chapter'] = 1
            config['active_project_dir'] = 'workspace'
            config['projects'] = {}

            with open('config/settings.json', 'w') as f:
                json.dump(config, f, indent=2)

            state_path = 'workspace/orchestrator_state.json'
            if os.path.exists(state_path):
                try:
                    os.remove(state_path)
                except Exception:
                    pass

            with STATE_LOCK:
                global STATUS
                STATUS = {
                    'stage': 'idle',
                    'progress': 0,
                    'message': 'Workspace cleared. Start a new project.',
                    'logs': '--- WORKSPACE CLEARED ---'
                }

            self.send_json({'success': True})
            return

        elif path == '/api/save_music':
            data = json.loads(raw_body.decode('utf-8'))
            config = load_settings()
            if 'music_library' not in config:
                config['music_library'] = {}
            config['music_library'].update(data)
            with open('config/settings.json', 'w') as f:
                json.dump(config, f, indent=2)
            self.send_json({'success': True})
            return

        elif path == '/api/upload_music':
            content_type = self.headers.get('Content-Type', '')
            if 'boundary=' not in content_type:
                self.send_json({'error': 'Invalid multipart'}, 400)
                return
            boundary = content_type.split('boundary=')[1].encode('utf-8')
            body = raw_body
            parts = body.split(b'--' + boundary)
            os.makedirs('input/music', exist_ok=True)
            saved_files = []
            for part in parts:
                if b'filename=' not in part:
                    continue
                header_sec, content = part.split(b'\r\n\r\n', 1)
                if content.endswith(b'\r\n'):
                    content = content[:-2]
                if content.endswith(b'--'):
                    content = content[:-2]

                for hline in header_sec.decode('utf-8', errors='ignore').split('\r\n'):
                    if 'filename=' in hline:
                        fname = hline.split('filename=')[1].strip().strip('"')
                        out_path = os.path.join('input/music', fname)
                        with open(out_path, 'wb') as f:
                            f.write(content)
                        saved_files.append(fname)
            self.send_json({'success': True, 'saved': saved_files})
            return

        elif path == '/api/save_frame_effects':
            data = json.loads(raw_body.decode('utf-8'))
            metadata_path = get_project_metadata_path()
            if not os.path.exists(metadata_path):
                metadata_path = 'workspace/panel_metadata.json'
            if os.path.exists(metadata_path):
                with open(metadata_path, 'r', encoding='utf-8') as f:
                    panels = json.load(f)
                update_map = {int(p['id']): p for p in data}
                for panel in panels:
                    uid = int(panel['id'])
                    if uid in update_map:
                        upd = update_map[uid]
                        panel['visual_effect'] = upd.get('visual_effect', '')
                        panel['duration_override'] = upd.get('duration_override', None)
                        panel['included'] = upd.get('included', True)
                        panel['ocr_text'] = upd.get('ocr_text', panel.get('ocr_text', ''))
                        panel['speaker'] = upd.get('speaker', panel.get('speaker', 'Narrator'))
                        panel['music_cue'] = upd.get('music_cue', '')
                with open(metadata_path, 'w', encoding='utf-8') as f:
                    json.dump(panels, f, indent=2)
            self.send_json({'success': True})
            return

        elif path == '/api/crop_panel':
            data = json.loads(raw_body.decode('utf-8'))
            filename = data.get('filename', '')
            x_pct = float(data.get('x', 0))
            y_pct = float(data.get('y', 0))
            w_pct = float(data.get('w', 100))
            h_pct = float(data.get('h', 100))
            preset = data.get('preset', '')

            proj_panels = get_project_panels_dir()
            panel_path = os.path.join(proj_panels, filename)
            if not os.path.exists(panel_path):
                panel_path = os.path.join('workspace', 'panels', filename)
            if not os.path.exists(panel_path):
                self.send_json({'error': f"Panel not found: {filename}"}, 404)
                return

            try:
                from PIL import Image
                img = Image.open(panel_path)
                orig_w, orig_h = img.size

                if preset:
                    ratio_map = {
                        '16:9': 1.7777777777777777,
                        '9:16': 0.5625,
                        '4:3': 1.3333333333333333,
                        '1:1': 1.0,
                        '3:4': 0.75,
                        'free': None
                    }
                    ratio = ratio_map.get(preset)
                    if ratio:
                        if orig_w / orig_h > ratio:
                            new_w = int(orig_h * ratio)
                            new_h = orig_h
                        else:
                            new_w = orig_w
                            new_h = int(orig_w / ratio)
                        cx, cy = orig_w // 2, orig_h // 2
                        left = max(0, cx - new_w // 2)
                        top = max(0, cy - new_h // 2)
                        right = left + new_w
                        bottom = top + new_h
                    else:
                        left, top, right, bottom = 0, 0, orig_w, orig_h
                else:
                    left = int(orig_w * x_pct / 100)
                    top = int(orig_h * y_pct / 100)
                    right = int(orig_w * (x_pct + w_pct) / 100)
                    bottom = int(orig_h * (y_pct + h_pct) / 100)
                    left = max(0, left)
                    top = max(0, top)
                    right = min(orig_w, right)
                    bottom = min(orig_h, bottom)

                backup = panel_path + '.bak'
                if not os.path.exists(backup):
                    shutil.copy2(panel_path, backup)

                cropped = img.crop((left, top, right, bottom))
                cropped.save(panel_path, quality=95)
                self.send_json({'success': True, 'new_size': [cropped.width, cropped.height]})
                return
            except ImportError:
                self.send_json({'error': 'Pillow not installed. Run: pip install Pillow'}, 500)
                return
            except Exception as e:
                self.send_json({'error': str(e)}, 500)
                return

        elif path == '/api/restore_crop':
            data = json.loads(raw_body.decode('utf-8'))
            filename = data.get('filename', '')
            proj_panels = get_project_panels_dir()
            panel_path = os.path.join(proj_panels, filename)
            if not os.path.exists(panel_path):
                panel_path = os.path.join('workspace', 'panels', filename)
            backup = panel_path + '.bak'
            if os.path.exists(backup):
                shutil.copy2(backup, panel_path)
                self.send_json({'success': True})
                return
            else:
                self.send_json({'error': 'No backup found'})
                return

        elif path == '/api/upload_pdf':
            content_type = self.headers.get('Content-Type', '')
            if not content_type or 'boundary=' not in content_type:
                self.send_json({'error': 'Invalid multipart content-type'}, 400)
                return
            boundary = content_type.split('boundary=')[1].encode('utf-8')
            body = raw_body
            parts = body.split(b'--' + boundary)
            saved = False
            for part in parts:
                if b'filename=' not in part:
                    continue
                headers_sec, content = part.split(b'\r\n\r\n', 1)
                if content.endswith(b'\r\n'):
                    content = content[:-2]
                if content.endswith(b'--'):
                    content = content[:-2]
                os.makedirs('input', exist_ok=True)
                with open('input/source.pdf', 'wb') as f:
                    f.write(content)
                saved = True
            if saved:
                self.send_json({'status': 'extracting'})
                threading.Thread(
                    target=run_agent_subprocess,
                    args=(['agents/agent1_extractor.py', '--pdf', 'input/source.pdf'], 'extracting', 'PDF extraction complete!')
                ).start()
                return
            else:
                self.send_json({'error': 'No file found in payload'}, 400)
                return

        elif path == '/api/scrape':
            data = json.loads(raw_body.decode('utf-8'))
            url = data.get('url', '').strip()
            if not url:
                self.send_json({'error': 'No URL provided'}, 400)
                return

            self.send_json({'status': 'scraping'})

            def run_scrape_and_extract():
                run_agent_subprocess(['agents/agent0_scraper.py', '--url', url], 'scraping', 'Scraped pages downloaded!')
                with STATE_LOCK:
                    is_error = STATUS['stage'] == 'error'
                if is_error:
                    return
                run_agent_subprocess(['agents/agent1_extractor.py', '--scraped-dir', 'workspace/scraped'], 'extracting', 'Scraped panels extraction complete!')

            threading.Thread(target=run_scrape_and_extract).start()
            return

        elif path == '/api/config':
            data = json.loads(raw_body.decode('utf-8'))
            save_settings(data)
            self.send_json({'success': True})
            return

        elif path == '/api/save_panels':
            panels = json.loads(raw_body.decode('utf-8'))
            metadata_path = get_project_metadata_path()
            with open(metadata_path, 'w', encoding='utf-8') as f:
                json.dump(panels, f, indent=2)

            ocr_raw_path = os.path.join(get_active_project_dir(), 'ocr_raw.txt')
            with open(ocr_raw_path, 'w', encoding='utf-8') as f:
                for p in panels:
                    f.write(f"[PANEL {p['id']}] {p['speaker']}: {p['ocr_text']}\n")

            self.send_json({'success': True})
            return

        elif path == '/api/save_script':
            data = json.loads(raw_body.decode('utf-8'))
            script_path = os.path.join(get_active_project_dir(), 'final_script.txt')
            with open(script_path, 'w', encoding='utf-8') as f:
                f.write(data['script'])
            with open('workspace/final_script.txt', 'w', encoding='utf-8') as f:
                f.write(data['script'])
            self.send_json({'success': True})
            return

        elif path == '/api/generate_script':
            data = json.loads(raw_body.decode('utf-8'))
            style = data.get('style', 'narrative')
            hook = data.get('hook', 'auto')
            self.send_json({'status': 'scriptwriting'})
            threading.Thread(
                target=run_agent_subprocess,
                args=(['agents/agent2_scriptwriter.py', '--style', style, '--hook', hook], 'scriptwriting', 'AI scriptwriting complete!')
            ).start()
            return

        elif path == '/api/generate_voice':
            data = json.loads(raw_body.decode('utf-8'))
            voice = data.get('voice', 'en-US-GuyNeural')
            save_settings({
                'edge_tts_voice': voice,
                'tts_engine': 'nvidia-nim' if ('resembleai' in voice or 'nvidia' in voice) else 'edge-tts'
            })
            self.send_json({'status': 'voicing'})
            threading.Thread(
                target=run_agent_subprocess,
                args=(['agents/agent3_voice.py'], 'voicing', 'Narration voice generation complete!')
            ).start()
            return

        elif path == '/api/compile':
            data = json.loads(raw_body.decode('utf-8'))
            save_settings({
                'bgm_volume': data.get('bgm_volume', 0.12),
                'ken_burns_zoom_rate': data.get('zoom_rate', 0.0003),
                'manga_genre': data.get('genre', 'action')
            })
            self.send_json({'status': 'compiling'})

            def run_compile_sequence():
                run_agent_subprocess(['agents/agent4_subtitles.py'], 'compiling', 'Subtitles generated!')
                with STATE_LOCK:
                    is_error = STATUS['stage'] == 'error'
                if is_error:
                    return
                run_agent_subprocess(['agents/agent5_compiler.py'], 'compiling', 'Video compilation complete!')

            threading.Thread(target=run_compile_sequence).start()
            return

        elif path == '/api/scrape_sequence':
            data = json.loads(raw_body.decode('utf-8'))
            main_url = data.get('url', '')
            import sys
            import re
            sys.path.append(os.path.dirname(os.path.abspath(__file__)))
            from agents.agent0_scraper import scrape_all_chapters
            
            try:
                urls = scrape_all_chapters(main_url)
                chapters = []
                for url in urls:
                    num = 1
                    nums = re.findall(r'\d+', url)
                    if nums: num = int(nums[-1])
                    chapters.append({'num': num, 'url': url})
                self.send_json({'status': 'success', 'chapters': chapters})
            except Exception as e:
                self.send_error(500, f"Scrape failed: {e}")
            return

        elif path == '/api/upload_pdf':
            content_type = self.headers.get('Content-Type', '')
            if 'multipart/form-data' not in content_type:
                self.send_error(400, "Must be multipart/form-data")
                return
            
            import cgi
            # In Python 3.12, cgi is deprecated, but we'll use it for simplicity or we can use email
            # A simpler way since it's just a PDF: read the boundary
            boundary = content_type.split("boundary=")[1].encode()
            parts = raw_body.split(boundary)
            pdf_data = None
            for part in parts:
                if b'filename=' in part and b'Content-Type: application/pdf' in part:
                    # extract content
                    header_end = part.find(b'\r\n\r\n')
                    if header_end != -1:
                        pdf_data = part[header_end+4:-4] # remove trailing \r\n--
            
            if pdf_data:
                os.makedirs("workspace/uploads", exist_ok=True)
                pdf_path = os.path.join("workspace", "uploads", "temp.pdf")
                with open(pdf_path, "wb") as f:
                    f.write(pdf_data)
                self.send_json({'status': 'success', 'pdf_path': pdf_path})
            else:
                self.send_error(400, "No PDF found in upload")
            return

        elif path == '/api/batch_generate':
            data = json.loads(raw_body.decode('utf-8'))
            project = data.get('project', 'eternally-regressing-knight')
            mode = data.get('mode', 'custom') # sequence, single, custom, pdf
            chapters = data.get('chapters', [1])
            chapters_str = ",".join(map(str, chapters))
            main_url = data.get('url', '')
            pdf_path = data.get('pdf_path', '')
            
            self.send_json({'status': 'batch_processing'})

            def run_batch():
                global CURRENT_PROCESS
                with STATE_LOCK:
                    STATUS['stage'] = 'batch_processing'
                    STATUS['message'] = f'Running batch...'
                    STATUS['progress'] = 0
                    STATUS['batch_details'] = 'Initializing...'
                
                cmd = ["python", "-u", "batch_processor.py", "--project", project]
                if mode == 'custom':
                    cmd.extend(["--chapters", chapters_str])
                elif mode == 'sequence':
                    cmd.extend(["--url", main_url, "--mode", "sequence"])
                elif mode == 'single':
                    cmd.extend(["--url", main_url, "--mode", "single"])
                elif mode == 'pdf':
                    cmd.extend(["--pdf", pdf_path, "--mode", "pdf"])
                elif mode == 'tasks':
                    tasks = data.get('tasks', [])
                    tasks_file = os.path.join("workspace", "batch_tasks.json")
                    with open(tasks_file, "w") as f:
                        json.dump(tasks, f)
                    cmd.extend(["--tasks_file", tasks_file, "--mode", "tasks"])
                
                try:
                    with open('workspace/batch.log', 'w') as f:
                        f.write(f"Starting batch with mode {mode}...\n")
                        
                    process = subprocess.Popen(
                        cmd,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        bufsize=1
                    )
                    
                    with STATE_LOCK:
                        CURRENT_PROCESS = process
                        
                    for line in iter(process.stdout.readline, ''):
                        with STATE_LOCK:
                            STATUS['logs'] += line
                            
                            # Parse detailed progress
                            if "Starting Chapter" in line:
                                ch_str = line.split("Starting Chapter")[-1].strip()
                                STATUS['batch_details'] = f'Processing Chapter {ch_str}'
                                STATUS['progress'] = 10
                            elif "[NODE: SCRAPE]" in line:
                                STATUS['batch_details'] = 'Scraping / Extracting Source'
                                STATUS['progress'] = 20
                            elif "[NODE: EXTRACT]" in line:
                                STATUS['batch_details'] = 'Running OCR & Cropping'
                                STATUS['progress'] = 40
                            elif "[NODE: SCRIPT]" in line:
                                STATUS['batch_details'] = 'AI Scripting & Voice Generation'
                                STATUS['progress'] = 60
                            elif "[NODE: AUDIO]" in line:
                                STATUS['batch_details'] = 'Generating TTS & Subtitles'
                                STATUS['progress'] = 80
                            elif "[NODE: COMPILER]" in line:
                                STATUS['batch_details'] = 'Compiling Video'
                                STATUS['progress'] = 90
                            elif "SUCCESS! Master video generated" in line:
                                STATUS['batch_details'] = 'Master Compilation Finished!'
                                STATUS['progress'] = 100
                            
                            with open('workspace/batch.log', 'a') as f:
                                f.write(line)
                                
                    process.stdout.close()
                    process.wait()
                    
                    with STATE_LOCK:
                        if process.returncode == 0:
                            STATUS['stage'] = 'idle'
                            STATUS['message'] = 'Batch processing completed!'
                            STATUS['progress'] = 100
                        else:
                            STATUS['stage'] = 'error'
                            STATUS['message'] = 'Batch processing failed'
                            STATUS['batch_details'] = 'Error encountered.'
                        CURRENT_PROCESS = None
                except Exception as e:
                    with STATE_LOCK:
                        STATUS['stage'] = 'error'
                        STATUS['message'] = f'Error starting batch: {str(e)}'
                        CURRENT_PROCESS = None

            threading.Thread(target=run_batch).start()
            return

        elif path == '/api/cancel':
            with STATE_LOCK:
                global CURRENT_PROCESS
                if CURRENT_PROCESS:
                    CURRENT_PROCESS.terminate()
                    CURRENT_PROCESS.kill()
                CURRENT_PROCESS = None
                STATUS['stage'] = 'idle'
                STATUS['progress'] = 0
                STATUS['message'] = 'Process cancelled by user'
                STATUS['logs'] += '\n--- CANCELLED BY USER ---\n'

            state_path = 'workspace/orchestrator_state.json'
            if os.path.exists(state_path):
                try:
                    with open(state_path, 'r', encoding='utf-8') as f:
                        curr = json.load(f)
                    curr['stage'] = 'idle'
                    curr['needs_review'] = False
                    with open(state_path, 'w', encoding='utf-8') as f:
                        json.dump(curr, f, indent=2)
                except Exception:
                    pass

            self.send_json({'success': True})
            return

        elif path == '/api/replace_panel':
            content_type = self.headers.get('Content-Type', '')
            proj_panels = get_project_panels_dir()
            
            if 'application/json' in content_type:
                data = json.loads(raw_body.decode('utf-8'))
                filename = data.get('filename', '')
                scraped_filename = data.get('scraped_filename', '')
                if not filename or not scraped_filename:
                    self.send_json({'error': 'Missing parameters'}, 400)
                    return
                panel_path = os.path.join(proj_panels, filename)
                scraped_dir = os.path.join(get_active_project_dir(), 'scraped')
                scraped_path = os.path.join(scraped_dir, scraped_filename)
                if not os.path.exists(scraped_path):
                    self.send_json({'error': f"Scraped image not found: {scraped_filename}"}, 404)
                    return
                backup = panel_path + '.bak'
                if os.path.exists(panel_path) and not os.path.exists(backup):
                    shutil.copy2(panel_path, backup)
                shutil.copy2(scraped_path, panel_path)
                self.send_json({'success': True})
                return
            elif 'multipart' in content_type:
                if 'boundary=' not in content_type:
                    self.send_json({'error': 'Invalid multipart'}, 400)
                    return
                boundary = content_type.split('boundary=')[1].encode('utf-8')
                body = raw_body
                parts = body.split(b'--' + boundary)
                
                from urllib.parse import parse_qs, urlparse
                parsed = urlparse(self.path)
                params = parse_qs(parsed.query)
                filename = params.get('filename', [''])[0]
                if not filename:
                    self.send_json({'error': 'Missing filename query parameter'}, 400)
                    return
                    
                panel_path = os.path.join(proj_panels, filename)
                saved = False
                for part in parts:
                    if b'filename=' not in part:
                        continue
                    header_sec, content = part.split(b'\r\n\r\n', 1)
                    if content.endswith(b'\r\n'):
                        content = content[:-2]
                    if content.endswith(b'--'):
                        content = content[:-2]
                    backup = panel_path + '.bak'
                    if os.path.exists(panel_path) and not os.path.exists(backup):
                        shutil.copy2(panel_path, backup)
                    with open(panel_path, 'wb') as f:
                        f.write(content)
                    saved = True
                if saved:
                    self.send_json({'success': True})
                    return
                else:
                    self.send_json({'error': 'No file parsed'}, 400)
                    return
            else:
                return

        elif path == '/api/start_orchestration':
            data = json.loads(raw_body.decode('utf-8'))
            url = data.get('url', '').strip()
            project = data.get('project', 'default').strip()
            if not url:
                self.send_json({'error': 'No URL provided'}, 400)
                return

            self.send_json({'status': 'discovering'})

            state_path = 'workspace/orchestrator_state.json'
            if os.path.exists(state_path):
                try:
                    os.remove(state_path)
                except Exception:
                    pass

            def run_orch_thread():
                env = os.environ.copy()
                env['PYTHONUNBUFFERED'] = '1'
                project_root = os.path.abspath('.')
                existing_pp = env.get('PYTHONPATH')
                if existing_pp:
                    env['PYTHONPATH'] = project_root + os.pathsep + existing_pp
                else:
                    env['PYTHONPATH'] = project_root

                subprocess.run(
                    [sys.executable, 'agents/orchestrator.py', '--url', url, '--project', project],
                    env=env,
                    cwd=project_root
                )

            threading.Thread(target=run_orch_thread).start()
            return

        elif path == '/api/approve_chapter':
            state_path = 'workspace/orchestrator_state.json'
            if os.path.exists(state_path):
                try:
                    with open(state_path, 'r', encoding='utf-8') as f:
                        state = json.load(f)
                    state['approved'] = True
                    state['needs_review'] = False
                    with open(state_path, 'w', encoding='utf-8') as f:
                        json.dump(state, f, indent=2)
                    self.send_json({'success': True})
                    return
                except Exception:
                    pass
            self.send_json({'error': 'No orchestrator session active'}, 400)
            return

        elif path == '/api/merge_project':
            data = json.loads(raw_body.decode('utf-8'))
            project = data.get('project', '').strip()
            if not project:
                self.send_json({'error': 'No project name provided'}, 400)
                return

            state_path = 'workspace/orchestrator_state.json'
            state = {}
            if os.path.exists(state_path):
                try:
                    with open(state_path, 'r') as f:
                        state = json.load(f)
                except Exception:
                    pass
            state['merge_progress'] = 0
            state['merge_message'] = 'Initializing merge...'
            state['merge_stage'] = 'merging'
            state['merge_success'] = None
            with open(state_path, 'w') as f:
                json.dump(state, f, indent=2)
            self.send_json({'success': True})

            def run_merge_thread():
                env = os.environ.copy()
                env['PYTHONUNBUFFERED'] = '1'
                project_root = os.path.abspath('.')
                existing_pp = env.get('PYTHONPATH')
                if existing_pp:
                    env['PYTHONPATH'] = project_root + os.pathsep + existing_pp
                else:
                    env['PYTHONPATH'] = project_root
                subprocess.run(
                    [sys.executable, 'agents/agent_merger.py', '--project', project],
                    env=env,
                    cwd=project_root
                )

            threading.Thread(target=run_merge_thread).start()
            return

        else:
            self.send_error(404, 'Endpoint not found')
            return

# ─────────────────────────────────────────────────────────────────
# Main Server Runner
# ─────────────────────────────────────────────────────────────────
def start_server():
    server = HTTPServer(("localhost", PORT), RecapRequestHandler)
    print(f"\n=============================================")
    print(f"  RECAPMANHA LOCAL AI WEB SERVER")
    print(f"  Running at: http://localhost:{PORT}")
    print(f"=============================================\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down server...")
        server.server_close()

if __name__ == "__main__":
    start_server()
