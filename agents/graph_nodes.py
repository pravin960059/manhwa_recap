import os
import sys
import json
import time
import requests
import subprocess
from agents.graph_state import ManhwaState

# We need the project root on sys.path to run subprocesses cleanly
_project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Provide a free public JSONBin ID. This should match the Colab Notebook's destination.
JSONBIN_URL = "https://api.myjson.online/v1/records/06ff73df-0d29-4595-9ff2-2a5b23d90f2f" # Example bin, wait, myjson is usually read-only or requires auth.
# Actually, since we decided to use localtunnel with a fixed subdomain:
FIXED_SUBDOMAIN = "manhwa-vlm-bridge-2026"
FIXED_COLAB_URL = f"https://{FIXED_SUBDOMAIN}.loca.lt"

def get_env():
    env = os.environ.copy()
    env["PYTHONPATH"] = _project_root
    return env

def node_cloud_discovery(state: ManhwaState) -> ManhwaState:
    """Check if the Colab VLM Bridge is alive."""
    print("[LANGGRAPH] Checking Colab VLM Bridge status...")
    
    # We test the endpoint by sending a dummy request or just checking if it resolves
    try:
        # Localtunnel requires the bypass header
        headers = {"Bypass-Tunnel-Reminder": "true"}
        res = requests.get(FIXED_COLAB_URL, headers=headers, timeout=5)
        # It's alive! Even if it returns 404 (because / isn't defined), the server is up.
        print(f"[LANGGRAPH] Colab Bridge is ONLINE at {FIXED_COLAB_URL}")
        state["vlm_api_url"] = FIXED_COLAB_URL
        state["is_paused"] = False
        return state
    except requests.RequestException:
        print("[LANGGRAPH] Colab Bridge is OFFLINE.")
        state["is_paused"] = True
        return state


def node_alert_and_wait(state: ManhwaState) -> ManhwaState:
    """If the bridge is offline, alert the user and pause."""
    print("\n" + "="*50)
    print("!!! GOOGLE COLAB BRIDGE OFFLINE !!!")
    print("1. Open this link: https://colab.research.google.com/")
    print("2. Upload the LocateAnything_Colab_Bridge.ipynb file.")
    print("3. Click Runtime -> Run All")
    print("="*50 + "\n")
    
    # Play a sound on Windows
    try:
        import winsound
        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
    except:
        pass
        
    print("[LANGGRAPH] Waiting 30 seconds before retrying...")
    time.sleep(30)
    return state


def node_scraper(state: ManhwaState) -> ManhwaState:
    """Run the scraping logic."""
    import glob
    scraped_dir = os.path.join(state["chapter_dir"], "scraped")
    os.makedirs(scraped_dir, exist_ok=True)
    existing_imgs = glob.glob(os.path.join(scraped_dir, "*.png")) + glob.glob(os.path.join(scraped_dir, "*.jpg"))
    if len(existing_imgs) > 0:
        print(f"[LANGGRAPH] Skipping Scraper: Found {len(existing_imgs)} existing images in {scraped_dir}")
        return state

    print(f"[LANGGRAPH] Running Scraper for Chapter {state['chapter_num']}")
    url = state.get("chapter_url", "") # Passed from orchestrator
    
    cmd = [
        sys.executable, "-u", "agents/agent0_scraper.py",
        "--source", "url",
        "--url", url,
        "--series", os.path.basename(os.path.dirname(state["chapter_dir"])),
        "--output", os.path.join(state["chapter_dir"], "scraped")
    ]
    res = subprocess.run(cmd, cwd=_project_root, env=get_env())
    if res.returncode != 0:
        state.setdefault("errors", []).append("Scraper failed")
    
    return state


def node_vlm_extractor(state: ManhwaState) -> ManhwaState:
    """Slice panels and extract text/visuals using RapidOCR + NVIDIA NIM VLM."""
    import glob
    from agents.agent1_extractor import get_panels, process_single_panel, RateLimiter
    from agents.common import load_config
    from rapidocr_onnxruntime import RapidOCR
    from concurrent.futures import ThreadPoolExecutor, as_completed
    from tqdm import tqdm
    
    print(f"[LANGGRAPH] Extracting panels and running VLM via RapidOCR + NIM...")
    scraped_dir = os.path.join(state["chapter_dir"], "scraped")
    panels_dir = os.path.join(state["chapter_dir"], "panels")
    os.makedirs(panels_dir, exist_ok=True)
    
    config = load_config()
    reader = RapidOCR()
    vlm_rpm = state.get("vlm_rpm", 35)
    rate_limiter = RateLimiter(vlm_rpm)
    
    image_files = sorted(glob.glob(os.path.join(scraped_dir, "*.png")) + glob.glob(os.path.join(scraped_dir, "*.jpg")))
    
    panel_list = []
    start_idx = 1
    for img_path in tqdm(image_files, desc="Slicing panels"):
        panels = get_panels(img_path, panels_dir, start_idx)
        panel_list.extend(panels)
        start_idx += len(panels)
        
    ocr_results = []
    
    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = {executor.submit(process_single_panel, i, p, config, reader, rate_limiter): i for i, p in enumerate(panel_list)}
        results_dict = {}
        for fut in tqdm(as_completed(futures), total=len(panel_list), desc="OCR + VLM"):
            results_dict[futures[fut]] = fut.result()
            
    for i in range(len(panel_list)):
        res = results_dict[i]
        if res and not res.get("is_meta", False):
            ocr_results.append(res)
        elif res:
            print(f"[LANGGRAPH] Skipping panel {res['panel_id']} (detected as meta/promo page)")
        
    state["ocr_results"] = ocr_results
    
    ocr_file = os.path.join(state["chapter_dir"], "ocr_raw.json")
    with open(ocr_file, "w") as f:
        json.dump(ocr_results, f, indent=4)
        
    return state


def node_scriptwriter(state: ManhwaState) -> ManhwaState:
    print(f"[LANGGRAPH] Generating Script...")
    state.setdefault("retry_counts", {})
    state.setdefault("errors", [])
    
    ocr_file = os.path.join(state["chapter_dir"], "ocr_raw.json")
    script_json = os.path.join(state["chapter_dir"], "final_script.json")
    script_txt = os.path.join(state["chapter_dir"], "final_script.txt")
    
    cmd = [
        sys.executable, "-u", "agents/agent2_scriptwriter.py",
        "--ocr", ocr_file,
        "--series", os.path.basename(os.path.dirname(state["chapter_dir"])),
        "--chapter", str(state["chapter_num"]),
        "--out-json", script_json,
        "--out-txt", script_txt
    ]
    res = subprocess.run(cmd, cwd=_project_root, env=get_env())
    
    if res.returncode != 0:
        state["errors"].append("Scriptwriter crashed")
        return state
        
    # Check word count
    try:
        with open(script_txt, "r", encoding="utf-8") as f:
            words = len(f.read().split())
            if words < 150:
                print(f"[LANGGRAPH] WARNING: Script is only {words} words. Rejecting.")
                state["errors"].append("Script too short")
            else:
                print(f"[LANGGRAPH] Script generated successfully ({words} words).")
    except Exception as e:
        state["errors"].append(f"Failed to read script: {e}")
        
    return state


def node_voice_and_subs(state: ManhwaState) -> ManhwaState:
    print(f"[LANGGRAPH] Generating Voice & Subtitles...")
    state.setdefault("retry_counts", {})
    state.setdefault("errors", [])
    script_json = os.path.join(state["chapter_dir"], "final_script.json")
    audio_dir = os.path.join(state["chapter_dir"], "audio")
    
    cmd = [
        sys.executable, "-u", "agents/agent3_voice.py",
        "--script", script_json,
        "--out-dir", audio_dir
    ]
    res1 = subprocess.run(cmd, cwd=_project_root, env=get_env())
    if res1.returncode != 0:
        state["errors"].append("Voice generation failed")
        return state
    
    # Run Agent 4 (Assuming it's merged or called agent4_subtitles.py)
    # Wait, earlier I found agent4_subtitles.py
    cmd_subs = [
        sys.executable, "-u", "agents/agent4_subtitles.py",
        "--script", script_json,
        "--audio-dir", audio_dir,
        "--out-ass", os.path.join(state["chapter_dir"], "subtitles.ass")
    ]
    res2 = subprocess.run(cmd_subs, cwd=_project_root, env=get_env())
    if res2.returncode != 0:
        state["errors"].append("Voice generation failed") # We route both back to voice_subs
        
    return state


def node_compiler(state: ManhwaState) -> ManhwaState:
    print(f"[LANGGRAPH] Compiling final video with GPU...")
    script_json = os.path.join(state["chapter_dir"], "final_script.json")
    audio_dir = os.path.join(state["chapter_dir"], "audio")
    panels_dir = os.path.join(state["chapter_dir"], "panels")
    output_mp4 = os.path.join(state["chapter_dir"], "final_video.mp4")
    
    cmd = [
        sys.executable, "-u", "agents/agent5_compiler.py",
        "--script", script_json,
        "--audio-dir", audio_dir,
        "--panels-dir", panels_dir,
        "--out-mp4", output_mp4
    ]
    res = subprocess.run(cmd, cwd=_project_root, env=get_env())
    
    if res.returncode != 0:
        state["errors"].append("Compiler failed")
        
    return state


def node_cloud_teardown(state: ManhwaState) -> ManhwaState:
    """Send shutdown signal to Colab to save quota."""
    if state.get("vlm_api_url"):
        print("[LANGGRAPH] Tearing down Colab Bridge...")
        try:
            requests.delete(f"{state['vlm_api_url']}/shutdown", timeout=5)
        except:
            pass # It's expected to timeout or error if it shuts down instantly
    return state
