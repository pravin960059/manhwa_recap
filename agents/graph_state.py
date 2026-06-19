from typing import TypedDict, List, Dict, Optional

class ManhwaState(TypedDict):
    """
    The state of the Manhwa processing pipeline.
    """
    chapter_num: int
    chapter_url: str
    project_dir: str
    chapter_dir: str
    
    # 1. Scraper State
    panel_paths: List[str]
    
    # 2. VLM State
    vlm_api_url: str
    vlm_rpm: int
    ocr_results: List[Dict] # Extracted boxes and text
    
    # 3. LLM State
    final_script: List[Dict]
    chapter_ending_cliffhanger: str
    
    # 4. Audio State
    audio_paths: List[str]
    subtitles_path: str
    
    # 5. Video State
    video_path: str
    
    # Error Handling & Control Flow
    errors: List[str]
    is_paused: bool
    retry_counts: Dict[str, int]
