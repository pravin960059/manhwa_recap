"""
SEO Metadata Generator for YouTube Manhwa Recaps
- Title formula: {manhwa} — {arc} (Ch. {start}–{end})
- Description with timestamps, hooks, tags
- Tags array for YouTube metadata
"""
import os
import json
import re


def sanitize_tag(text: str) -> str:
    """Convert text to YouTube-safe tag (alphanumeric + underscore only)."""
    return re.sub(r'[^a-zA-Z0-9_]', '', text.replace(' ', '_'))


def extract_arc_from_script(script_json: str) -> str:
    """Extract arc name or main character focus from script."""
    with open(script_json, 'r', encoding='utf-8') as f:
        data = json.load(f)
    
    script = data.get('script', [])
    character_mentions = {}
    
    for panel in script:
        narration = panel.get('narration', '')
        for word in re.findall(r'[A-Z][a-z]+', narration):
            if len(word) > 3:
                character_mentions[word] = character_mentions.get(word, 0) + 1
    
    if character_mentions:
        top_char = max(character_mentions, key=character_mentions.get)
        return f"{top_char} Arc"
    
    return "Latest Chapters"


def generate_timestamps(script_json: str, audio_dir: str) -> list:
    """Generate chapter timestamps from audio files."""
    timestamps = []
    audio_files = sorted([f for f in os.listdir(audio_dir) if f.endswith('.wav')])
    
    current_time = 0
    for i, audio_file in enumerate(audio_files):
        audio_path = os.path.join(audio_dir, audio_file)
        try:
            import soundfile as sf
            _, sample_rate = sf.read(audio_path)
            duration = len(sf.read(audio_path)[0]) / sample_rate
        except Exception:
            duration = 5.0
        
        minutes = int(current_time // 60)
        seconds = int(current_time % 60)
        timestamps.append(f"{minutes}:{seconds:02d} - Panel {i+1}")
        current_time += duration
    
    return timestamps


def generate_seo_metadata(
    script_json: str,
    audio_dir: str,
    manhwa_name: str,
    start_chapter: int,
    end_chapter: int,
    output_path: str,
    config: dict = None
):
    """Generate complete SEO metadata for YouTube upload."""
    
    config = config or {}
    seo_config = config.get('seo_defaults', {})
    
    arc = extract_arc_from_script(script_json)
    timestamps = generate_timestamps(script_json, audio_dir)
    timestamps_str = '\n'.join(timestamps)
    
    hook = f"Watch {manhwa_name} chapters {start_chapter} to {end_chapter} explained in {arc}."
    
    title = seo_config.get('title_formula', "{manhwa} — {arc} (Ch. {start}–{end})").format(
        manhwa=manhwa_name,
        arc=arc,
        start=start_chapter,
        end=end_chapter
    )
    
    description = seo_config.get('description_template', "{manhwa} Chapter {start} to {end} recap. {hook}\n\nTimestamps:\n{timestamps}\n\n#manhwa #recap #{manhwa_tag}").format(
        manhwa=manhwa_name,
        start=start_chapter,
        end=end_chapter,
        hook=hook,
        timestamps=timestamps_str,
        manhwa_tag=sanitize_tag(manhwa_name)
    )
    
    tags_template = seo_config.get('tags', ["manhwa", "recap", "manhwa recap", "{manhwa_tag}", "manga", "webtoon"])
    tags = [tag.format(manhwa_tag=sanitize_tag(manhwa_name)) for tag in tags_template]
    
    metadata = {
        'title': title,
        'description': description,
        'tags': tags,
        'timestamps': timestamps,
        'chapter_range': {'start': start_chapter, 'end': end_chapter},
        'thumbnail_recommendations': {
            'style': seo_config.get('thumbnail_text_style', 'bold_stroke'),
            'palette': seo_config.get('thumbnail_palette', ['#FF0000', '#000000', '#FFD700']),
            'focus': 'character_face_expression',
            'text_overlay': f"Ch. {start_chapter}-{end_chapter}"
        }
    }
    
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(metadata, f, indent=2, ensure_ascii=False)
    
    print(f"[SEO] Generated metadata: {title}")
    print(f"[SEO] Tags: {', '.join(tags)}")
    return metadata


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--script", required=True)
    parser.add_argument("--audio-dir", required=True)
    parser.add_argument("--manhwa", required=True)
    parser.add_argument("--start-ch", type=int, required=True)
    parser.add_argument("--end-ch", type=int, required=True)
    parser.add_argument("--out-json", required=True)
    parser.add_argument("--config", help="Path to settings.json")
    args = parser.parse_args()
    
    config = {}
    if args.config and os.path.exists(args.config):
        with open(args.config, 'r') as f:
            config = json.load(f)
    
    generate_seo_metadata(
        args.script,
        args.audio_dir,
        args.manhwa,
        args.start_ch,
        args.end_ch,
        args.out_json,
        config
    )