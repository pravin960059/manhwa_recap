import os
import sys
import json
import re
import sqlite3
import subprocess
from typing import TypedDict, List, Dict, Any, Optional
from langgraph.graph import StateGraph, END
from langgraph.checkpoint.sqlite import SqliteSaver
from agents.common import load_config, get_workspace_dir, get_logger

log = get_logger("orchestrator")
_project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _project_root not in sys.path:
    sys.path.insert(0, _project_root)

# Default database path for pipeline state
DEFAULT_DB_PATH = os.path.join("workspace", "projects", "pipeline.db")

def get_pipeline_db_path(project_name: str) -> str:
    """Get the database path for a project."""
    safe_name = re.sub(r'[<>:"/\\|?*]', '_', str(project_name)).strip()
    return os.path.join("workspace", "projects", safe_name, "pipeline.db")

def get_state_manager(project_name: str):
    """Get a PipelineStateManager for the given project."""
    from agents.pipeline_state import get_state_manager as _get_sm
    db_path = get_pipeline_db_path(project_name)
    return _get_sm(db_path, project_name)

def get_node_state_manager(state: Dict[str, Any]):
    """Retrieve state manager reliably, falling back to dynamic lookup by project_name."""
    state_mgr = state.get('_state_manager')
    if state_mgr is not None:
        return state_mgr
    project_name = state.get('project_name')
    if project_name:
        try:
            return get_state_manager(project_name)
        except Exception as e:
            log.warning(f"Failed to get state manager for {project_name}: {e}")
    return None

def update_server_status(stage, progress, message, logs_append=None, needs_review=False, current_chapter=None):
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
    update_server_status(stage_name, 0, f"Chapter {ch_num}: {stage_name}...",
                         f"\n--- Starting {stage_name.upper()} ---")

    try:
        p = subprocess.Popen(
            [sys.executable, "-u"] + cmd_args,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1, env=env, cwd=_project_root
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
            update_server_status(stage_name, 100, f"Chapter {ch_num}: {success_message}",
                                 f"--- SUCCESS: {success_message} ---")
            return True
        else:
            update_server_status("error", 0, f"Chapter {ch_num}: failed at {stage_name}",
                                 f"--- ERROR: Failed with code {rc} ---")
            raise RuntimeError(f"Agent {stage_name} failed with code {rc}")
    except Exception as e:
        update_server_status("error", 0, f"Chapter {ch_num}: exception {e}",
                             f"--- EXCEPTION: {e} ---")
        raise RuntimeError(f"Agent execution error: {e}")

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
    analysis_file: str
    script_json: str
    script_txt: str
    audio_dir: str
    sub_file: str
    final_video: str
    thumb_file: str
    error: str

def init_project(state: PipelineState) -> PipelineState:
    log.info(f"Initializing project: {state['project_name']}")
    
    # Initialize SQLite database and state manager
    try:
        from agents.database import init_schema
        from agents.pipeline_state import get_state_manager as _get_sm
        db_path = get_pipeline_db_path(state['project_name'])
        init_schema(db_path)
        state_mgr = _get_sm(db_path, state['project_name'])
        state['_state_manager'] = state_mgr
        log.info(f"SQLite database initialized: {db_path}")
    except Exception as e:
        log.warning(f"SQLite initialization failed: {e}")
        state['_state_manager'] = None
    
    try:
        from agents.memory import cleanup_character_catalog
        result = cleanup_character_catalog(state['project_name'])
        log.info(f"Memory cleanup: kept {result['kept']}, removed {result['removed']} garbage entries")
    except Exception as e:
        log.warning(f"Memory cleanup skipped: {e}")
    
    # Initialize vector memory
    try:
        from agents.memory_vector import update_vector_memory_from_json
        vm = update_vector_memory_from_json(state['project_name'])
        log.info(f"Vector memory initialized: {vm.get_stats()}")
    except Exception as e:
        log.warning(f"Vector memory initialization skipped: {e}")
    return state

def discover_chapters(state: PipelineState) -> PipelineState:
    if state.get("chapters"):
        chs = state["chapters"]
        log.info(f"Range mode: {len(chs)} chapters ({chs[0]['num']}..{chs[-1]['num']})")
        return {"current_chapter_index": 0}
    if state.get("active_chapter_num"):
        log.info(f"Single chapter mode: Chapter {state['active_chapter_num']}")
        return {"chapters": [{"num": state["active_chapter_num"], "url": state["start_url"]}], "current_chapter_index": 0}
    update_server_status("discovering", 10, "Discovering chapters...")
    from agents.agent0_scraper import discover_chapters as do_discover
    chapters = do_discover(state["start_url"])
    if not chapters:
        return {"error": "No chapters discovered"}
    log.info(f"Discovered {len(chapters)} chapters to process.")
    return {"chapters": chapters, "current_chapter_index": 0}

def setup_chapter_dirs(state: PipelineState) -> PipelineState:
    idx = state["current_chapter_index"]
    ch_num = state["chapters"][idx]["num"]
    project = state["project_name"]
    safe_name = re.sub(r'[<>:"/\\|?*]', '_', str(project)).strip()
    proj_dir = os.path.join("workspace", "projects", safe_name, f"chapter_{ch_num}")
    dirs = {
        "scraped_dir": os.path.join(proj_dir, "scraped"),
        "panels_dir": os.path.join(proj_dir, "panels"),
        "audio_dir": os.path.join(proj_dir, "audio")
    }
    for d in dirs.values():
        os.makedirs(d, exist_ok=True)
    log.info(f"Chapter {ch_num} directories set up -> {proj_dir}")
    return {
        "active_chapter_num": ch_num,
        "proj_dir": proj_dir,
        "scraped_dir": dirs["scraped_dir"],
        "panels_dir": dirs["panels_dir"],
        "ocr_file": os.path.join(proj_dir, "ocr_raw.json"),
        "analysis_file": os.path.join(proj_dir, "chapter_analysis.json"),
        "script_json": os.path.join(proj_dir, "final_script.json"),
        "script_txt": os.path.join(proj_dir, "final_script.txt"),
        "audio_dir": dirs["audio_dir"],
        "sub_file": os.path.join(proj_dir, "subtitles.ass"),
        "final_video": os.path.join(proj_dir, "final_video.mp4"),
        "thumb_file": os.path.join(proj_dir, "thumbnail.png")
    }

def run_scraper(state: PipelineState) -> PipelineState:
    ch_num = state["active_chapter_num"]
    ch_url = state["chapters"][state["current_chapter_index"]]["url"]
    log.info(f"Scraping Chapter {ch_num} from {ch_url}")
    
    # Update status in SQLite
    state_mgr = get_node_state_manager(state)
    if state_mgr:
        state_mgr.ensure_chapter_exists(ch_num, ch_url)
        state_mgr.update_chapter_status(ch_num, "scraping")
    
    if ch_url.endswith(".pdf"):
        cmd = ["agents/agent0_scraper.py", "--source", "pdf", "--pdf", ch_url,
               "--series", state["project_name"], "--output", state["scraped_dir"]]
    else:
        cmd = ["agents/agent0_scraper.py", "--source", "url", "--url", ch_url,
               "--series", state["project_name"], "--output", state["scraped_dir"]]
               
    success = run_agent_subprocess(cmd, "scraping", f"Chapter {ch_num} scraped", ch_num)
    if not success:
        if state_mgr:
            state_mgr.update_chapter_status(ch_num, "failed", "Scraping failed")
        return {"error": f"Failed scraping Chapter {ch_num}"}
    
    # Mark scraping complete (use "scraped" which is valid in schema)
    if state_mgr:
        state_mgr.update_chapter_status(ch_num, "scraped")
    
    return _quality_check(state, "scraped", lambda s: len(os.listdir(s["scraped_dir"])) > 0)

def run_extractor(state: PipelineState) -> PipelineState:
    ch_num = state["active_chapter_num"]
    log.info(f"Extracting panels for Chapter {ch_num}")
    
    # Update status in SQLite
    state_mgr = get_node_state_manager(state)
    if state_mgr:
        state_mgr.update_chapter_status(ch_num, "extracting")
    
    cmd = ["agents/agent1_extractor.py", "--scraped-dir", state["scraped_dir"],
           "--output", state["panels_dir"], "--ocr-output", state["ocr_file"],
           "--project", state["project_name"]]
    success = run_agent_subprocess(cmd, "extracting", f"Chapter {ch_num} extracted", ch_num)
    if not success:
        if state_mgr:
            state_mgr.update_chapter_status(ch_num, "failed", "Extraction failed")
        return {"error": f"Failed extracting panels for Chapter {ch_num}"}
    
    # Write panels to SQLite (dual-write)
    if state_mgr:
        try:
            with open(state["ocr_file"], "r", encoding="utf-8") as f:
                ocr_data = json.load(f)
            
            # Get chapter_id
            chapter_id = state_mgr.ensure_chapter_exists(ch_num)
            
            # Write each panel
            panels = ocr_data if isinstance(ocr_data, list) else list(ocr_data.values())
            for panel in panels:
                state_mgr.write_panel_to_db(chapter_id, panel)
            
            log.info(f"Wrote {len(panels)} panels to SQLite")
            state_mgr.update_chapter_status(ch_num, "extracted")
        except Exception as e:
            log.warning(f"Failed to write panels to SQLite: {e}")
    
    return _quality_check(state, "ocr", lambda s: os.path.exists(s["ocr_file"]))

def run_thinker(state: PipelineState) -> PipelineState:
    ch_num = state["active_chapter_num"]
    log.info(f"Running thinking agent for Chapter {ch_num}")
    
    # Update status in SQLite
    state_mgr = get_node_state_manager(state)
    if state_mgr:
        state_mgr.update_chapter_status(ch_num, "thinking")
    
    cmd = ["agents/agent_think.py",
           "--ocr", state["ocr_file"],
           "--series", state["project_name"],
           "--chapter", str(ch_num),
           "--output", state["analysis_file"]]
    success = run_agent_subprocess(cmd, "thinking", f"Chapter {ch_num} analyzed", ch_num)
    
    if not success:
        log.warning(f"Thinking agent failed for Chapter {ch_num} — scriptwriter will use raw OCR")
        if state_mgr:
            state_mgr.update_chapter_status(ch_num, "failed", "Thinking failed")
        return state
    
    # Write analysis to SQLite (dual-write)
    if state_mgr and os.path.exists(state["analysis_file"]):
        try:
            with open(state["analysis_file"], "r", encoding="utf-8") as f:
                analysis = json.load(f)
            
            # Get chapter_id
            chapter_id = state_mgr.ensure_chapter_exists(ch_num)
            
            # Write characters from analysis
            char_appearances = analysis.get("character_appearances", {})
            for char_name, char_info in char_appearances.items():
                if isinstance(char_info, dict):
                    gender = char_info.get("gender", "unknown")
                    role = char_info.get("role", "minor")
                else:
                    gender = "unknown"
                    role = "minor"
                state_mgr.write_character_to_db(char_name, gender, role, ch_num)
            
            # Write relationships
            relationships = analysis.get("relationships", [])
            for rel in relationships:
                if isinstance(rel, dict):
                    state_mgr.write_relationship_to_db(
                        rel.get("source", ""),
                        rel.get("target", ""),
                        rel.get("type", "related")
                    )
            
            log.info(f"Wrote analysis to SQLite: {len(char_appearances)} characters")
            state_mgr.update_chapter_status(ch_num, "thought")
        except Exception as e:
            log.warning(f"Failed to write analysis to SQLite: {e}")
    
    return state

def run_scriptwriter(state: PipelineState) -> PipelineState:
    ch_num = state["active_chapter_num"]
    log.info(f"Scriptwriting for Chapter {ch_num}")
    
    # Update status in SQLite
    state_mgr = get_node_state_manager(state)
    if state_mgr:
        state_mgr.update_chapter_status(ch_num, "scriptwriting")
    
    cmd = ["agents/agent2_scriptwriter.py", "--ocr", state["ocr_file"],
           "--series", state["project_name"], "--chapter", str(ch_num),
           "--out-json", state["script_json"], "--out-txt", state["script_txt"]]
    if os.path.exists(state.get("analysis_file", "")):
        cmd += ["--analysis", state["analysis_file"]]
        
    max_attempts = 3
    word_count_threshold = 500
    
    for attempt in range(1, max_attempts + 1):
        if attempt > 1:
            log.info(f"Attempting script expansion retry {attempt}/{max_attempts}...")
            os.environ["SCRIPT_EXPAND_RETRY"] = "true"
        else:
            os.environ.pop("SCRIPT_EXPAND_RETRY", None)
            
        success = run_agent_subprocess(cmd, "scriptwriting", f"Script generated (attempt {attempt})", ch_num)
        if not success:
            os.environ.pop("SCRIPT_EXPAND_RETRY", None)
            if state_mgr:
                state_mgr.update_chapter_status(ch_num, "failed", f"Scriptwriting failed on attempt {attempt}")
            return {"error": f"Failed scriptwriting for Chapter {ch_num}"}
            
        # Verify generated script word count
        if os.path.exists(state["script_json"]):
            try:
                with open(state["script_json"], "r", encoding="utf-8") as f:
                    script_data = json.load(f)
                script_items = script_data.get("script", [])
                word_count = sum(len(p.get("narration", "").split()) if isinstance(p, dict) else len(str(p).split()) for p in script_items)
                log.info(f"Chapter {ch_num} script word count: {word_count} (Threshold: {word_count_threshold})")
                
                if word_count >= word_count_threshold:
                    log.info(f"Script passed word count threshold check ({word_count} >= {word_count_threshold} words).")
                    break
                elif attempt < max_attempts:
                    log.warning(f"Script is too short ({word_count} words). Triggering expansion retry...")
                else:
                    log.warning(f"Script is still short ({word_count} words) after max attempts, proceeding with fallback.")
            except Exception as e:
                log.warning(f"Error checking script word count: {e}")
                break
                
    os.environ.pop("SCRIPT_EXPAND_RETRY", None)
    
    # Quality gate: check for generic labels
    if state_mgr and os.path.exists(state["script_json"]):
        passed, issues = state_mgr.check_script_quality(state["script_json"])
        if not passed:
            log.warning(f"Quality gate issues: {issues}")
            # For now, log but don't fail (can be made stricter later)
        
        # Write script to SQLite
        chapter_id = state_mgr.ensure_chapter_exists(ch_num)
        state_mgr.write_script_to_db(chapter_id, state["script_json"])
        state_mgr.update_chapter_status(ch_num, "scripted")
    
    return _quality_check(state, "script", lambda s: os.path.exists(s["script_json"]))

def run_voice(state: PipelineState) -> PipelineState:
    ch_num = state["active_chapter_num"]
    log.info(f"Generating voice for Chapter {ch_num}")
    
    # Update status in SQLite
    state_mgr = get_node_state_manager(state)
    if state_mgr:
        state_mgr.update_chapter_status(ch_num, "voicing")
    
    success = run_agent_subprocess(
        ["agents/agent3_voice.py", "--script", state["script_json"], "--out-dir", state["audio_dir"]],
        "voicing", "Voice generated", ch_num)
    if not success:
        if state_mgr:
            state_mgr.update_chapter_status(ch_num, "failed", "Voice generation failed")
        return {"error": f"Failed voicing for Chapter {ch_num}"}
    
    if state_mgr:
        state_mgr.update_chapter_status(ch_num, "voiced")
    
    return state

def run_subtitles(state: PipelineState) -> PipelineState:
    ch_num = state["active_chapter_num"]
    log.info(f"Generating subtitles for Chapter {ch_num}")
    
    # Update status in SQLite
    state_mgr = get_node_state_manager(state)
    if state_mgr:
        state_mgr.update_chapter_status(ch_num, "subtitling")
    
    success = run_agent_subprocess(
        ["agents/agent4_subtitles.py", "--script", state["script_json"],
         "--audio-dir", state["audio_dir"], "--out-ass", state["sub_file"]],
        "subtitling", "Subtitles generated", ch_num)
    if not success:
        if state_mgr:
            state_mgr.update_chapter_status(ch_num, "failed", "Subtitling failed")
        return {"error": f"Failed subtitling for Chapter {ch_num}"}
    
    if state_mgr:
        state_mgr.update_chapter_status(ch_num, "subtitled")
    
    return state

def run_compiler(state: PipelineState) -> PipelineState:
    ch_num = state["active_chapter_num"]
    log.info(f"Compiling video for Chapter {ch_num}")
    
    # Update status in SQLite
    state_mgr = get_node_state_manager(state)
    if state_mgr:
        state_mgr.update_chapter_status(ch_num, "compiling")
    
    update_server_status("compiling", 0, f"Chapter {ch_num}: Compiling...")
    cmd = ["agents/agent5_compiler.py", "--script", state["script_json"],
           "--audio-dir", state["audio_dir"], "--panels-dir", state["panels_dir"],
           "--out-mp4", state["final_video"]]
    if os.path.exists(state["sub_file"]):
        cmd += ["--ass", state["sub_file"]]
    success = run_agent_subprocess(cmd, "compiling", "Video compiled!", ch_num)
    if not success:
        if state_mgr:
            state_mgr.update_chapter_status(ch_num, "failed", "Compilation failed")
        return {"error": f"Failed compiling for Chapter {ch_num}"}
    
    if state_mgr:
        state_mgr.update_chapter_status(ch_num, "compiled")
    
    return _quality_check(state, "video", lambda s: os.path.exists(s["final_video"]))

def run_thumbnail(state: PipelineState) -> PipelineState:
    ch_num = state["active_chapter_num"]
    log.info(f"Generating thumbnail for Chapter {ch_num}")
    
    # Update status in SQLite
    state_mgr = get_node_state_manager(state)
    if state_mgr:
        state_mgr.update_chapter_status(ch_num, "thumbnail")
    
    success = run_agent_subprocess(
        ["agents/agent6_thumbnail.py", "--script", state["script_json"],
         "--ocr", state["ocr_file"], "--panels-dir", state["panels_dir"],
         "--out-thumb", state["thumb_file"],
         "--series", state["project_name"], "--chapter", str(ch_num)],
        "thumbnail", "Thumbnail generated!", ch_num)
    if not success:
        if state_mgr:
            state_mgr.update_chapter_status(ch_num, "failed", "Thumbnail failed")
        return {"error": f"Failed thumbnail generation for Chapter {ch_num}"}
    
    if state_mgr:
        state_mgr.update_chapter_status(ch_num, "done")
    
    return state

def increment_chapter(state: PipelineState) -> PipelineState:
    ch_num = state["active_chapter_num"]
    log.info(f"Chapter {ch_num} complete!")
    update_server_status("idle", 100, f"Chapter {ch_num} complete!",
                         f"========== FINISHED CHAPTER {ch_num} ==========")
    
    # Mark chapter as done in SQLite
    state_mgr = get_node_state_manager(state)
    if state_mgr:
        state_mgr.update_chapter_status(ch_num, "done")
    
    try:
        from agents.memory import export_memory_html
        html_path = export_memory_html(state["project_name"])
        log.info(f"Memory graph updated: {html_path}")
    except Exception as e:
        log.warning(f"Memory graph export failed: {e}")
    
    # Update vector memory with new chapter data
    try:
        from agents.memory_vector import update_vector_memory_from_json
        vm = update_vector_memory_from_json(state["project_name"])
        log.info(f"Vector memory updated: {vm.get_stats()}")
    except Exception as e:
        log.warning(f"Vector memory update failed: {e}")
    
    # Flush tracing to ensure all spans are sent
    try:
        from agents.common import flush_tracing
        flush_tracing()
    except Exception as e:
        log.debug(f"Tracing flush skipped: {e}")

    try:
        from evals.metrics import run_evaluation
        from agents.common import CostTracker
        ct = CostTracker.get_instance()
        eval_results = run_evaluation(state["project_name"], ch_num)
        regression = False
        if eval_results:
            passed = [r for r in eval_results if r.passed]
            failed = [r for r in eval_results if not r.passed]
            log.info(f"Eval: {len(passed)}/{len(eval_results)} passed")
            if failed:
                for r in failed:
                    log.warning(f"Eval FAIL panel={r.panel_id}: {r.notes}")
                regression = any(
                    getattr(r, "regression", False) for r in failed
                )
            if regression:
                log.error("REGRESSION DETECTED — quality dropped vs prior chapter")
                update_server_status("eval_failed", 0,
                                     f"Chapter {ch_num} regression! See logs.")
            eval_path = f"workspace/{state['project_name']}/eval_results.json"
            os.makedirs(os.path.dirname(eval_path), exist_ok=True)
            with open(eval_path, "w") as f:
                import dataclasses
                json.dump(
                    {"chapter": ch_num,
                     "total": len(eval_results),
                     "passed": len(passed),
                     "failed": len(failed),
                     "regression": regression,
                     "cost_usd": ct.total_cost,
                     "results": [dataclasses.asdict(r) for r in eval_results]},
                    f, indent=2, default=str)
            log.info(f"Eval report written: {eval_path}")
        ct.reset()
    except Exception as e:
        log.debug(f"Eval skipped: {e}")

    return {"current_chapter_index": state["current_chapter_index"] + 1}

def _quality_check(state, stage, check_fn):
    try:
        if check_fn(state):
            log.info(f"Quality gate PASSED: {stage}")
            return state
        log.warning(f"Quality gate FAILED: {stage}")
        return {"error": f"Quality check failed at {stage}"}
    except Exception as e:
        log.warning(f"Quality check error at {stage}: {e}")
        return {"error": f"Quality check error at {stage}: {e}"}

def route_error(state: PipelineState) -> str:
    if state.get("error"):
        log.error(f"Halting due to error: {state['error']}")
        return "end"
    return "continue"

def route_loop(state: PipelineState) -> str:
    if state.get("error"):
        return "end"
    if state["current_chapter_index"] < len(state["chapters"]):
        return "setup_chapter_dirs"
    return "end"

workflow = StateGraph(PipelineState)
workflow.add_node("init_project", init_project)
workflow.add_node("discover_chapters", discover_chapters)
workflow.add_node("setup_chapter_dirs", setup_chapter_dirs)
workflow.add_node("run_scraper", run_scraper)
workflow.add_node("run_extractor", run_extractor)
workflow.add_node("run_thinker", run_thinker)
workflow.add_node("run_scriptwriter", run_scriptwriter)
workflow.add_node("run_voice", run_voice)
workflow.add_node("run_subtitles", run_subtitles)
workflow.add_node("run_compiler", run_compiler)
workflow.add_node("run_thumbnail", run_thumbnail)
workflow.add_node("increment_chapter", increment_chapter)

workflow.set_entry_point("init_project")
workflow.add_edge("init_project", "discover_chapters")
workflow.add_conditional_edges("discover_chapters", route_error, {"end": END, "continue": "setup_chapter_dirs"})
workflow.add_edge("setup_chapter_dirs", "run_scraper")
workflow.add_conditional_edges("run_scraper", route_error, {"end": END, "continue": "run_extractor"})
workflow.add_conditional_edges("run_extractor", route_error, {"end": END, "continue": "run_thinker"})
workflow.add_edge("run_thinker", "run_scriptwriter")
workflow.add_conditional_edges("run_scriptwriter", route_error, {"end": END, "continue": "run_voice"})
workflow.add_conditional_edges("run_voice", route_error, {"end": END, "continue": "run_subtitles"})
workflow.add_conditional_edges("run_subtitles", route_error, {"end": END, "continue": "run_compiler"})
workflow.add_conditional_edges("run_compiler", route_error, {"end": END, "continue": "run_thumbnail"})
workflow.add_conditional_edges("run_thumbnail", route_error, {"end": END, "continue": "increment_chapter"})
workflow.add_conditional_edges("increment_chapter", route_loop, {"end": END, "setup_chapter_dirs": "setup_chapter_dirs"})

os.makedirs("workspace", exist_ok=True)
conn = sqlite3.connect("workspace/checkpoints.sqlite", check_same_thread=False)
memory_checkpointer = SqliteSaver(conn)
app = workflow.compile(checkpointer=memory_checkpointer)

def process_new_chapters(start_url, project_name):
    """
    Process all detected new chapters through the pipeline.
    
    Scans for new chapters, marks them as detected, then processes each
    through the full pipeline (scrape → extract → think → script → compile).
    
    Args:
        start_url: Series URL to scan for new chapters
        project_name: Project name
    
    Returns:
        List of processed chapter numbers
    """
    from agents.pipeline_state import get_state_manager as _get_sm
    from agents.weekly_detector import scan_for_new_chapters, mark_chapter_processed, get_detected_chapters
    
    db_path = get_pipeline_db_path(project_name)
    state_mgr = _get_sm(db_path, project_name)
    
    # Scan for new chapters
    new_chapters = scan_for_new_chapters(db_path, state_mgr.series_id, start_url)
    
    if not new_chapters:
        log.info("No new chapters detected")
        state_mgr.close()
        return []
    
    log.info(f"Detected {len(new_chapters)} new chapters: {[ch['num'] for ch in new_chapters]}")
    
    # Get detected chapters (those marked but not yet processed)
    detected = get_detected_chapters(db_path, state_mgr.series_id)
    state_mgr.close()
    
    processed = []
    for ch in detected:
        ch_num = ch["chapter_number"]
        ch_url = ch.get("url") or f"{start_url.rsplit('chapter', 1)[0]}chapter{ch_num}"
        
        log.info(f"Processing chapter {ch_num}...")
        
        try:
            run_orchestration(
                start_url=ch_url,
                project_name=project_name,
                active_chapter=str(ch_num)
            )
            
            # Mark as processed
            mark_chapter_processed(db_path, state_mgr.series_id, ch_num)
            processed.append(ch_num)
            log.info(f"Chapter {ch_num} processed successfully")
        
        except Exception as e:
            log.error(f"Failed to process chapter {ch_num}: {e}")
    
    return processed

def run_orchestration(start_url, project_name, active_chapter=None, from_chapter=None, to_chapter=None, resume=False):
    """
    Run the orchestration pipeline.
    
    Args:
        start_url: Starting URL for chapter discovery
        project_name: Project name
        active_chapter: Single chapter number to process
        from_chapter: Range start chapter
        to_chapter: Range end chapter
        resume: If True, resume from last incomplete chapter
    """
    initial_state = {
        "project_name": project_name,
        "start_url": start_url,
        "error": None,
    }

    # Resume mode: find last incomplete chapter
    if resume:
        try:
            from agents.pipeline_state import get_state_manager as _get_sm
            db_path = get_pipeline_db_path(project_name)
            state_mgr = _get_sm(db_path, project_name)
            
            # Find chapters that are not done
            conn = state_mgr._get_conn()
            incomplete = conn.execute("""
                SELECT chapter_number FROM chapters 
                WHERE series_id = ? AND status != 'done'
                ORDER BY chapter_number DESC
                LIMIT 1
            """, (state_mgr.series_id,)).fetchone()
            
            if incomplete:
                active_chapter = str(incomplete["chapter_number"])
                log.info(f"Resume mode: found incomplete chapter {active_chapter}")
            else:
                log.info("Resume mode: all chapters complete, nothing to do")
                return
            
            state_mgr.close()
        except Exception as e:
            log.warning(f"Resume check failed: {e}")

    if from_chapter is not None and to_chapter is not None:
        # Explicit range mode: seed the chapter list up front.
        from agents.agent0_scraper import chapters_in_range
        chapters = chapters_in_range(start_url, from_chapter, to_chapter)
        initial_state["chapters"] = chapters
        initial_state["active_chapter_num"] = None
        thread_id = f"{project_name}_{chapters[0]['num']}-{chapters[-1]['num']}"
    else:
        try:
            ch_num = int(active_chapter) if active_chapter else None
        except ValueError:
            ch_num = 1
        initial_state["active_chapter_num"] = ch_num
        thread_id = f"{project_name}_{active_chapter}" if active_chapter else f"{project_name}_full"

    config = {"configurable": {"thread_id": thread_id}}
    log.info(f"Starting LangGraph Orchestrator (Thread: {thread_id})...")
    for event in app.stream(initial_state, config):
        for key, value in event.items():
            log.info(f"Graph Node Completed: {key}")

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Run autonomous manhwa agentic flow v2 with LangGraph")
    parser.add_argument("--url", required=True, help="Starting URL")
    parser.add_argument("--project", required=True, help="Manhwa Project name")
    parser.add_argument("--chapter", help="Active chapter number (optional)")
    parser.add_argument("--from-chapter", type=int, help="Range start chapter (optional)")
    parser.add_argument("--to-chapter", type=int, help="Range end chapter (optional)")
    parser.add_argument("--resume", action="store_true", help="Resume from last incomplete chapter")
    parser.add_argument("--detect", action="store_true", help="Detect and process new chapters")
    args = parser.parse_args()
    
    if args.detect:
        # Weekly detection mode
        processed = process_new_chapters(args.url, args.project)
        if processed:
            print(f"Processed {len(processed)} chapters: {processed}")
        else:
            print("No new chapters to process.")
    else:
        run_orchestration(args.url, args.project, args.chapter,
                          from_chapter=args.from_chapter, to_chapter=args.to_chapter,
                          resume=args.resume)
