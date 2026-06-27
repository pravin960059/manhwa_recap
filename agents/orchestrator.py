"""
AUTONOMOUS CHAPTER ORCHESTRATOR - v2 (LangGraph Edition)
- Manages sequential chapter processing using StateGraph
- Checkpoints to SQLite to allow resumption after failure
"""
import os
import sys
import json
import sqlite3
import subprocess
from typing import TypedDict, List, Dict, Any, Optional

from langgraph.graph import StateGraph, END
from langgraph.checkpoint.sqlite import SqliteSaver

# Ensure project root on PATH
_project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _project_root not in sys.path:
    sys.path.insert(0, _project_root)

from agents.common import load_config, get_workspace_dir

def load_settings():
    config_path = "config/settings.json"
    if os.path.exists(config_path):
        with open(config_path, "r") as f:
            return json.load(f)
    return {}

def update_server_status(stage, progress, message, logs_append=None, needs_review=False, current_chapter=None):
    """Write status to shared JSON file that server read/polls"""
    status_path = "workspace/orchestrator_state.json"
    os.makedirs(os.path.dirname(status_path), exist_ok=True)
    
    state = {}
    if os.path.exists(status_path):
        try:
            with open(status_path, "r") as f:
                state = json.load(f)
        except Exception:
            pass
            
    state["stage"] = stage
    state["progress"] = progress
    state["message"] = message
    state["needs_review"] = needs_review
    state["current_chapter"] = current_chapter
    
    if logs_append:
        state["logs"] = state.get("logs", "") + logs_append + "\n"
        
    with open(status_path, "w") as f:
        json.dump(state, f, indent=2)

def run_agent_subprocess(cmd_args, stage_name, success_message, ch_num):
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONPATH"] = _project_root + (os.pathsep + env.get("PYTHONPATH", "") if env.get("PYTHONPATH") else "")
    
    update_server_status(stage_name, 0, f"Chapter {ch_num}: {stage_name}...", f"\n--- [ORCHESTRATOR] Starting {stage_name.upper()} ---")
    
    try:
        p = subprocess.Popen(
            [sys.executable, "-u"] + cmd_args,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            env=env,
            cwd=_project_root
        )
        
        while True:
            line = p.stdout.readline()
            if not line and p.poll() is not None:
                break
            if line:
                print(line, end="")
                update_server_status(stage_name, -1, f"Chapter {ch_num}: {stage_name}...", line.strip("\n"))
                
        rc = p.wait()
        if rc == 0:
            update_server_status(stage_name, 100, f"Chapter {ch_num}: {success_message}", f"--- [ORCHESTRATOR] SUCCESS: {success_message} ---")
            return True
        else:
            update_server_status("error", 0, f"Chapter {ch_num}: failed at {stage_name}", f"--- [ORCHESTRATOR] ERROR: Failed with code {rc} ---")
            raise RuntimeError(f"Agent {stage_name} failed with code {rc}")
            
    except Exception as e:
        update_server_status("error", 0, f"Chapter {ch_num}: exception {e}", f"--- [ORCHESTRATOR] EXCEPTION: {e} ---")
        raise RuntimeError(f"Agent execution error: {e}")

# ==========================================
# LangGraph State & Nodes
# ==========================================

class PipelineState(TypedDict):
    project_name: str
    start_url: str
    chapters: List[Dict[str, Any]]
    current_chapter_index: int
    active_chapter_num: int
    proj_dir: str
    scraped_dir: str
    panels_dir: str
    ocr_file: str
    script_json: str
    script_txt: str
    audio_dir: str
    sub_file: str
    final_video: str
    thumb_file: str
    seo_file: str
    upload_url: str
    error: str

def init_project(state: PipelineState) -> PipelineState:
    print(f"[ORCHESTRATOR] Initializing project: {state['project_name']}")
    return state

def discover_chapters(state: PipelineState) -> PipelineState:
    # If a specific chapter is requested, bypass discovery
    if state.get("active_chapter_num"):
        print(f"[ORCHESTRATOR] Single chapter mode: Chapter {state['active_chapter_num']}")
        return {"chapters": [{"num": state["active_chapter_num"], "url": state["start_url"]}], "current_chapter_index": 0}
        
    update_server_status("discovering", 10, "Discovering chapters...", "--- [ORCHESTRATOR] Discovering chapters... ---")
    from agents.agent0_scraper import discover_chapters as do_discover
    chapters = do_discover(state["start_url"])
    if not chapters:
        return {"error": "No chapters discovered"}
    print(f"[ORCHESTRATOR] Discovered {len(chapters)} chapters to process.")
    return {"chapters": chapters, "current_chapter_index": 0}

def setup_chapter_dirs(state: PipelineState) -> PipelineState:
    idx = state["current_chapter_index"]
    ch_num = state["chapters"][idx]["num"]
    project = state["project_name"]
    
    import re
    safe_name = re.sub(r'[<>:"/\\|?*]', '_', str(project)).strip()
    proj_dir = os.path.join("workspace", "projects", safe_name, f"chapter_{ch_num}").replace("\\", "/")
    
    dirs = {
        "scraped_dir": os.path.join(proj_dir, "scraped"),
        "panels_dir": os.path.join(proj_dir, "panels"),
        "audio_dir": os.path.join(proj_dir, "audio")
    }
    
    for d in dirs.values():
        os.makedirs(d, exist_ok=True)
        
    return {
        "active_chapter_num": ch_num,
        "proj_dir": proj_dir,
        "scraped_dir": dirs["scraped_dir"],
        "panels_dir": dirs["panels_dir"],
        "ocr_file": os.path.join(proj_dir, "ocr_raw.json"),
        "script_json": os.path.join(proj_dir, "final_script.json"),
        "script_txt": os.path.join(proj_dir, "final_script.txt"),
        "audio_dir": dirs["audio_dir"],
        "sub_file": os.path.join(proj_dir, "subtitles.ass"),
        "final_video": os.path.join(proj_dir, "final_video.mp4"),
        "thumb_file": os.path.join(proj_dir, "thumbnail.png"),
        "seo_file": os.path.join(proj_dir, "seo_metadata.json"),
        "upload_url": ""
    }

def run_scraper(state: PipelineState) -> PipelineState:
    ch_num = state["active_chapter_num"]
    ch_url = state["chapters"][state["current_chapter_index"]]["url"]
    
    success = run_agent_subprocess(
        ["agents/agent0_scraper.py", "--source", "url", "--url", ch_url, "--series", state["project_name"], "--output", state["scraped_dir"]],
        "scraping", f"Chapter {ch_num} scraped panels downloaded", ch_num
    )
    if not success: return {"error": f"Failed scraping Chapter {ch_num}"}
    return state

def run_extractor(state: PipelineState) -> PipelineState:
    ch_num = state["active_chapter_num"]
    success = run_agent_subprocess(
        ["agents/agent1_extractor.py", "--scraped-dir", state["scraped_dir"], "--output", state["panels_dir"], "--ocr-output", state["ocr_file"]],
        "extracting", f"Chapter {ch_num} panels extracted", ch_num
    )
    if not success: return {"error": f"Failed extracting panels for Chapter {ch_num}"}
    return state

def run_scriptwriter(state: PipelineState) -> PipelineState:
    ch_num = state["active_chapter_num"]
    success = run_agent_subprocess(
        ["agents/agent2_scriptwriter.py", "--ocr", state["ocr_file"], "--series", state["project_name"], "--chapter", str(ch_num), "--out-json", state["script_json"], "--out-txt", state["script_txt"]],
        "scriptwriting", "Narration script generated", ch_num
    )
    if not success: return {"error": f"Failed scriptwriting for Chapter {ch_num}"}
    return state

def run_voice(state: PipelineState) -> PipelineState:
    ch_num = state["active_chapter_num"]
    config = load_settings()
    tts_engine = config.get("tts_engine", "edge-tts")
    edge_tts_voice = config.get("edge_tts_voice", "en-US-GuyNeural")
    
    success = run_agent_subprocess(
        ["agents/agent3_voice.py", "--script", state["script_json"], "--out-dir", state["audio_dir"], "--tts-engine", tts_engine, "--edge-tts-voice", edge_tts_voice],
        "voicing", "Narration voice generated", ch_num
    )
    if not success: return {"error": f"Failed voicing for Chapter {ch_num}"}
    return state

def run_subtitles(state: PipelineState) -> PipelineState:
    ch_num = state["active_chapter_num"]
    success = run_agent_subprocess(
        ["agents/agent4_subtitles.py", "--script", state["script_json"], "--audio-dir", state["audio_dir"], "--out-ass", state["sub_file"]],
        "subtitling", "Subtitles generated", ch_num
    )
    if not success: return {"error": f"Failed subtitling for Chapter {ch_num}"}
    return state

def run_compiler(state: PipelineState) -> PipelineState:
    ch_num = state["active_chapter_num"]
    update_server_status("compiling", 0, f"Chapter {ch_num}: Compiling final video...", f"--- [ORCHESTRATOR] Automatically compiling final video... ---")
    success = run_agent_subprocess(
        ["agents/agent5_compiler.py", "--script", state["script_json"], "--audio-dir", state["audio_dir"], "--panels-dir", state["panels_dir"], "--out-mp4", state["final_video"]],
        "compiling", "Video compiled successfully!", ch_num
    )
    if not success: return {"error": f"Failed compiling for Chapter {ch_num}"}
    return state

def run_thumbnail(state: PipelineState) -> PipelineState:
    ch_num = state["active_chapter_num"]
    success = run_agent_subprocess(
        ["agents/agent6_thumbnail.py", "--script", state["script_json"], "--ocr", state["ocr_file"], "--panels-dir", state["panels_dir"], "--out-thumb", state["thumb_file"]],
        "thumbnail", "Thumbnail generated!", ch_num
    )
    if not success: return {"error": f"Failed thumbnail generation for Chapter {ch_num}"}
    return state

def run_seo(state: PipelineState) -> PipelineState:
    ch_num = state["active_chapter_num"]
    config = load_settings()
    manhwa_name = config.get("active_project", state.get("project_name", "Manhwa"))
    start_ch = ch_num
    end_ch = min(ch_num + config.get("max_chapters", 3) - 1, ch_num + 2)
    
    success = run_agent_subprocess(
        ["agents/seo/generator.py", "--script", state["script_json"], "--audio-dir", state["audio_dir"], "--manhwa", manhwa_name, "--start-ch", str(start_ch), "--end-ch", str(end_ch), "--out-json", state["seo_file"], "--config", "config/settings.json"],
        "seo", "SEO metadata generated!", ch_num
    )
    if not success: return {"error": f"Failed SEO generation for Chapter {ch_num}"}
    return state

def run_upload(state: PipelineState) -> PipelineState:
    ch_num = state["active_chapter_num"]
    config = load_settings()
    
    # Check if SEO metadata exists
    if not os.path.exists(state["seo_file"]):
        return {"error": f"SEO metadata not found for Chapter {ch_num}"}
    
    # Check if video exists
    if not os.path.exists(state["final_video"]):
        return {"error": f"Final video not found for Chapter {ch_num}"}
    
    # Check if thumbnail exists
    if not os.path.exists(state["thumb_file"]):
        return {"error": f"Thumbnail not found for Chapter {ch_num}"}
    
    # Default to public upload
    privacy = "public"
    
    success = run_agent_subprocess(
        ["agents/agent7_uploader.py", "--video", state["final_video"], "--seo-json", state["seo_file"], "--thumbnail", state["thumb_file"], "--privacy", privacy],
        "uploading", f"Video uploaded to YouTube (Chapter {ch_num})", ch_num
    )
    if not success: return {"error": f"Failed upload for Chapter {ch_num}"}
    
    # Read upload URL from record
    upload_url = ""
    try:
        upload_dir = os.path.join("workspace", "uploads")
        if os.path.exists(upload_dir):
            for f in os.listdir(upload_dir):
                if f.startswith("upload_") and f.endswith(".json"):
                    with open(os.path.join(upload_dir, f), "r") as fp:
                        record = json.load(fp)
                        upload_url = record.get("video_url", "")
                        break
    except Exception:
        pass
    
    return {"upload_url": upload_url}

def increment_chapter(state: PipelineState) -> PipelineState:
    ch_num = state["active_chapter_num"]
    update_server_status("idle", 100, f"Chapter {ch_num} complete!", f"=========================================\n  FINISHED CHAPTER {ch_num} SUCCESSFULLY\n=========================================")
    return {"current_chapter_index": state["current_chapter_index"] + 1}

def route_error(state: PipelineState) -> str:
    if state.get("error"):
        print(f"[ORCHESTRATOR] Halting due to error: {state['error']}")
        return "end"
    return "continue"

def route_loop(state: PipelineState) -> str:
    if state.get("error"):
        return "end"
    if state["current_chapter_index"] < len(state["chapters"]):
        return "setup_chapter_dirs"
    return "end"

# Build Graph
workflow = StateGraph(PipelineState)

workflow.add_node("init_project", init_project)
workflow.add_node("discover_chapters", discover_chapters)
workflow.add_node("setup_chapter_dirs", setup_chapter_dirs)
workflow.add_node("run_scraper", run_scraper)
workflow.add_node("run_extractor", run_extractor)
workflow.add_node("run_scriptwriter", run_scriptwriter)
workflow.add_node("run_voice", run_voice)
workflow.add_node("run_subtitles", run_subtitles)
workflow.add_node("run_compiler", run_compiler)
workflow.add_node("run_thumbnail", run_thumbnail)
workflow.add_node("run_seo", run_seo)
workflow.add_node("run_upload", run_upload)
workflow.add_node("increment_chapter", increment_chapter)

workflow.set_entry_point("init_project")
workflow.add_edge("init_project", "discover_chapters")
workflow.add_conditional_edges("discover_chapters", route_error, {"end": END, "continue": "setup_chapter_dirs"})

workflow.add_edge("setup_chapter_dirs", "run_scraper")
workflow.add_conditional_edges("run_scraper", route_error, {"end": END, "continue": "run_extractor"})
workflow.add_conditional_edges("run_extractor", route_error, {"end": END, "continue": "run_scriptwriter"})
workflow.add_conditional_edges("run_scriptwriter", route_error, {"end": END, "continue": "run_voice"})
workflow.add_conditional_edges("run_voice", route_error, {"end": END, "continue": "run_subtitles"})
workflow.add_conditional_edges("run_subtitles", route_error, {"end": END, "continue": "run_compiler"})
workflow.add_conditional_edges("run_compiler", route_error, {"end": END, "continue": "run_thumbnail"})
workflow.add_conditional_edges("run_thumbnail", route_error, {"end": END, "continue": "run_seo"})
workflow.add_conditional_edges("run_seo", route_error, {"end": END, "continue": "run_upload"})
workflow.add_conditional_edges("run_upload", route_error, {"end": END, "continue": "increment_chapter"})

workflow.add_conditional_edges("increment_chapter", route_loop, {"end": END, "setup_chapter_dirs": "setup_chapter_dirs"})

# Setup checkpointer
os.makedirs("workspace", exist_ok=True)
conn = sqlite3.connect("workspace/checkpoints.sqlite", check_same_thread=False)
memory = SqliteSaver(conn)
app = workflow.compile(checkpointer=memory)

def run_orchestration(start_url, project_name, active_chapter=None):
    try:
        ch_num = int(active_chapter) if active_chapter else None
    except ValueError:
        ch_num = 1
        
    initial_state = {
        "project_name": project_name,
        "start_url": start_url,
        "active_chapter_num": ch_num,
        "error": None
    }
    
    thread_id = f"{project_name}_{active_chapter}" if active_chapter else f"{project_name}_full"
    config = {"configurable": {"thread_id": thread_id}}
    
    print(f"\n[ORCHESTRATOR] Starting LangGraph Orchestrator (Thread: {thread_id})...")
    
    for event in app.stream(initial_state, config):
        for key, value in event.items():
            print(f"[Graph Node Completed] -> {key}")

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Run autonomous manhwa agentic flow v2 with LangGraph")
    parser.add_argument("--url", required=True, help="Starting URL")
    parser.add_argument("--project", required=True, help="Manhwa Project name")
    parser.add_argument("--chapter", help="Active chapter number (optional)")
    args = parser.parse_args()
    
    run_orchestration(args.url, args.project, args.chapter)
