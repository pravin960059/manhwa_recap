import os
import sys
from langgraph.graph import StateGraph, END
from agents.graph_state import ManhwaState
from agents.graph_nodes import (
    node_scraper,
    node_vlm_extractor,
    node_scriptwriter,
    node_voice_and_subs,
    node_compiler
)

def route_extractor(state: ManhwaState) -> str:
    if "Scraper failed" in state.get("errors", []):
        count = state.get("retry_counts", {}).get("scraper", 0)
        if count < 2:
            state["retry_counts"]["scraper"] = count + 1
            state["errors"] = [e for e in state["errors"] if e != "Scraper failed"]
            print(f"[LANGGRAPH] Retrying Scraper (Attempt {count + 1})")
            return "scraper"
    return "vlm_extractor"

def route_scriptwriter(state: ManhwaState) -> str:
    if "Script too short" in state.get("errors", []) or "Scriptwriter crashed" in state.get("errors", []):
        count = state.get("retry_counts", {}).get("scriptwriter", 0)
        if count < 2:
            state["retry_counts"]["scriptwriter"] = count + 1
            state["errors"] = [e for e in state["errors"] if e not in ("Script too short", "Scriptwriter crashed")]
            print(f"[LANGGRAPH] Retrying Scriptwriter (Attempt {count + 1})")
            return "scriptwriter"
    return "voice_subs"

def route_voice(state: ManhwaState) -> str:
    if "Voice generation failed" in state.get("errors", []):
        count = state.get("retry_counts", {}).get("voice", 0)
        if count < 2:
            state["retry_counts"]["voice"] = count + 1
            state["errors"] = [e for e in state["errors"] if e != "Voice generation failed"]
            print(f"[LANGGRAPH] Retrying Voice/Subs (Attempt {count + 1})")
            return "voice_subs"
    return "compiler"

def build_graph() -> StateGraph:
    workflow = StateGraph(ManhwaState)
    
    # 1. Add Nodes
    workflow.add_node("scraper", node_scraper)
    workflow.add_node("vlm_extractor", node_vlm_extractor)
    workflow.add_node("scriptwriter", node_scriptwriter)
    workflow.add_node("voice_subs", node_voice_and_subs)
    workflow.add_node("compiler", node_compiler)
    
    # 2. Define Edges (Loops)
    workflow.set_entry_point("scraper")
    
    workflow.add_conditional_edges("scraper", route_extractor)
    workflow.add_edge("vlm_extractor", "scriptwriter")
    workflow.add_conditional_edges("scriptwriter", route_scriptwriter)
    workflow.add_conditional_edges("voice_subs", route_voice)
    workflow.add_edge("compiler", END)
    
    return workflow.compile()

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True, help="URL to manhwa chapter")
    parser.add_argument("--project", required=True, help="Project Name")
    parser.add_argument("--chapter", required=True, type=int, help="Chapter Number")
    parser.add_argument("--vlm-rpm", type=int, default=35, help="NIM Rate limit (requests per min)")
    args = parser.parse_args()
    
    project_dir = os.path.join("workspace", "projects", args.project).replace("\\", "/")
    chapter_dir = os.path.join(project_dir, f"chapter_{args.chapter}").replace("\\", "/")
    os.makedirs(chapter_dir, exist_ok=True)
    
    initial_state = {
        "chapter_num": args.chapter,
        "chapter_url": args.url,
        "project_dir": project_dir,
        "chapter_dir": chapter_dir,
        "panel_paths": [],
        "vlm_api_url": "",
        "vlm_rpm": args.vlm_rpm,
        "ocr_results": [],
        "final_script": [],
        "chapter_ending_cliffhanger": "",
        "audio_paths": [],
        "subtitles_path": "",
        "video_path": "",
        "errors": [],
        "is_paused": False
    }
    
    print("="*60)
    print(f"STARTING AGENTIC PIPELINE FOR CHAPTER {args.chapter}")
    print("="*60)
    
    app = build_graph()
    
    # Run the graph
    for output in app.stream(initial_state):
        # LangGraph returns a dict mapping node_name to state updates
        for key, value in output.items():
            print(f"\n[OK] Finished node: '{key}'\n")
            
    print("="*60)
    print("PIPELINE COMPLETE!")
    print("="*60)
