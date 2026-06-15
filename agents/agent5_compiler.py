"""
AGENT 5: FFmpeg Video Compiler
- Combines: panels + narration + subtitles + scene-specific music
- Applies per-panel visual effects (genre-aware color grading)
- Single-pass mode (default): ffconcat with per-image duration, one NVENC pass
- Multi-clip fallback mode: per-clip rendering + concat (legacy, for edge cases)
- Duration auto-validation after compile
- Outputs: final_video.mp4 (YouTube ready)
"""

import subprocess
import os
import json
import glob
import shutil
import re
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
from agents.common import load_config, get_workspace_dir


_nvenc_cache = None

def check_nvenc() -> bool:
    global _nvenc_cache
    if _nvenc_cache is not None:
        return _nvenc_cache
    try:
        result = subprocess.run(["ffmpeg", "-encoders"], capture_output=True, text=True)
        _nvenc_cache = "h264_nvenc" in result.stdout
        return _nvenc_cache
    except Exception:
        _nvenc_cache = False
        return False

def get_audio_duration(audio_path: str) -> float:
    cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", audio_path
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    try:
        return float(result.stdout.strip())
    except Exception:
        return 0.0

def run(
    panels_dir: str = None,
    audio_file: str = None,
    subtitle_file: str = None,
    bgm_file: str = "input/bg_music.mp3",
    output_file: str = None
):
    print(f"[AGENT 5] Compiling final video...")

    workspace_dir = get_workspace_dir()
    if not panels_dir:
        panels_dir = os.path.join(workspace_dir, "panels")
    if not audio_file:
        audio_file = os.path.join(workspace_dir, "narration.mp3")
    if not subtitle_file:
        subtitle_file = os.path.join(workspace_dir, "subtitles.srt")
    if not output_file:
        output_file = os.path.join(workspace_dir, "final_video.mp4")

    if os.path.exists(output_file) and os.path.getsize(output_file) > 1000:
        print(f"[AGENT 5] Video already compiled at {output_file}. Skipping.")
        return output_file

    os.makedirs(os.path.dirname(output_file), exist_ok=True)

    config = load_config()
    genre = config.get("manga_genre", "action")
    bgm_vol = config.get("bgm_volume", 0.12)
    fps = config.get("output_fps", 30)
    music_dir = "input/music"
    compiler_mode = config.get("compiler_mode", "single_pass")

    metadata_path = os.path.join(workspace_dir, "panel_metadata.json")
    panels_meta = []
    if os.path.exists(metadata_path):
        try:
            with open(metadata_path, "r", encoding="utf-8") as f:
                all_meta = json.load(f)
            panels_meta = [
                p for p in sorted(all_meta, key=lambda x: x["id"])
                if p.get("included", True)
            ]
            panels = [
                os.path.join(panels_dir, p["filename"])
                for p in panels_meta
            ]
        except Exception as e:
            print(f"[AGENT 5] Warning: metadata parse failed ({e}), using glob.")
            panels = sorted(glob.glob(os.path.join(panels_dir, "panel_*.png")))
            panels_meta = [{"id": i+1, "visual_effect": "", "duration_override": None, "music_cue": ""} for i in range(len(panels))]
    else:
        panels = sorted(glob.glob(os.path.join(panels_dir, "panel_*.png")))
        panels_meta = [{"id": i+1, "visual_effect": "", "duration_override": None, "music_cue": ""} for i in range(len(panels))]

    if not panels:
        raise FileNotFoundError(f"No included panels found in {panels_dir}")

    total_panels = len(panels)
    audio_duration = get_audio_duration(audio_file)

    included_pids = {p.get("id") for p in panels_meta if p.get("id") is not None}

    script_path = os.path.join(workspace_dir, "final_script.txt")
    panel_word_counts = {}
    total_words = 0
    hook_words = 0
    next_chapter_words = 0

    if os.path.exists(script_path):
        with open(script_path, "r", encoding="utf-8") as f:
            script_text = f.read()

        # Parse HOOK
        hook_match = re.search(r'\[HOOK\]\s*(.*?)(?=\[|$)', script_text, re.DOTALL)
        if hook_match:
            hook_words = len(hook_match.group(1).strip().split())

        # Parse NEXT CHAPTER
        next_match = re.search(r'\[NEXT\s+CHAPTER\]\s*(.*?)(?=\[|$)', script_text, re.DOTALL)
        if next_match:
            next_chapter_words = len(next_match.group(1).strip().split())

        # Parse PANELS
        blocks = re.split(r'\[PANEL\s+(\d+)\]', script_text)
        for j in range(1, len(blocks), 2):
            pid = int(blocks[j])
            text = blocks[j+1].strip()
            # Strip out any subsequent headers like [NEXT CHAPTER] if they got caught in splitting
            if "[" in text:
                text = text.split("[")[0].strip()

            if pid not in included_pids or text.startswith("(Skip:"):
                panel_word_counts[pid] = 0
            else:
                panel_word_counts[pid] = len(text.split())

    # Add hook words to first included panel, next_chapter words to last included panel
    included_pids_sorted = sorted(list(included_pids))
    if included_pids_sorted:
        first_pid = included_pids_sorted[0]
        last_pid = included_pids_sorted[-1]
        panel_word_counts[first_pid] = panel_word_counts.get(first_pid, 0) + hook_words
        panel_word_counts[last_pid] = panel_word_counts.get(last_pid, 0) + next_chapter_words

    total_words = sum(panel_word_counts.values())

    base_panel_dur = audio_duration / max(total_panels, 1)

    video_res = config.get("video_resolution", "1920x1080")
    try:
        width, height = [int(x) for x in video_res.lower().split("x")]
    except Exception:
        width, height = 1920, 1080
    is_portrait = (width < height)
    print(f"[AGENT 5] {width}x{height} | {total_panels} panels | {audio_duration:.1f}s | {total_words} words | genre={genre} | mode={compiler_mode}")

    GENRE_BASE = {
        "action":  "eq=contrast=1.06:saturation=1.12",
        "romance": "hue=h=15:s=1.05,eq=contrast=1.02:saturation=1.1:brightness=0.03",
        "horror":  "eq=contrast=1.15:saturation=0.6:brightness=-0.05",
        "mystery": "eq=contrast=1.08:saturation=0.75",
        "fantasy": "hue=h=-10:s=1.2,eq=contrast=1.04:saturation=1.2",
        "comedy":  "eq=contrast=1.0:saturation=1.3:brightness=0.05",
        "sad":     "hue=h=200:s=0.5,eq=contrast=1.05:saturation=0.55:brightness=-0.05",
    }
    genre_base_filter = GENRE_BASE.get(genre, GENRE_BASE["action"])

    vf_filter = (
        f"split[bg_src][fg_src];"
        f"[bg_src]scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},boxblur=luma_radius=5:luma_power=2[bg];"
        f"[fg_src]scale={width}:{height}:force_original_aspect_ratio=decrease[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2,"
        f"{genre_base_filter},"
        f"fps={fps},"
        f"setsar=1"
    )

    word_timing_path = os.path.join(workspace_dir, "narration.words.json")
    narration_words = None
    if os.path.exists(word_timing_path) and os.path.getsize(word_timing_path) > 10:
        try:
            with open(word_timing_path, "r", encoding="utf-8") as f:
                narration_words = json.load(f)
        except Exception:
            pass

    panel_durations = []
    if narration_words and total_words > 0 and len(narration_words) >= total_words * 0.8:
        word_cursor = 0
        for i, pmeta in enumerate(panels_meta):
            pid = pmeta.get("id", i + 1)
            p_words = panel_word_counts.get(pid, 0)
            if p_words > 0 and word_cursor + p_words <= len(narration_words):
                first = narration_words[word_cursor]
                last = narration_words[word_cursor + p_words - 1]
                panel_durations.append(last["offset"] + last["duration"] - first["offset"])
            else:
                panel_durations.append(base_panel_dur)
            word_cursor += p_words
        print(f"[AGENT 5] Using real word-boundary timestamps for {len(panel_durations)} panels")
    else:
        for i, pmeta in enumerate(panels_meta):
            dur_override = pmeta.get("duration_override", None)
            if dur_override:
                panel_durations.append(float(dur_override))
            else:
                pid = pmeta.get("id", i + 1)
                p_words = panel_word_counts.get(pid, 0)
                dur = max(1.0, (p_words / total_words) * audio_duration) if total_words > 0 else base_panel_dur
                panel_durations.append(dur)

    has_nvenc = check_nvenc()
    v_codec = "h264_nvenc" if has_nvenc else "libx264"
    nvenc_opts = ["-pix_fmt", "yuv420p", "-preset", "p4", "-cq", "20"] if has_nvenc else ["-pix_fmt", "yuv420p"]
    sw_opts = ["-preset", "fast", "-crf", "18"]

    panel_timings = []
    cursor = 0.0
    for i, (panel_path, pdur) in enumerate(zip(panels, panel_durations)):
        music_cue = panels_meta[i].get("music_cue", "") or ""
        panel_timings.append((cursor, cursor + pdur, music_cue))
        cursor += pdur

    ###########################################################################
    # SINGLE-PASS MODE (default): ffconcat with per-image duration
    ###########################################################################
    temp_concat_path = os.path.abspath(os.path.join(workspace_dir, "temp_concat.mp4"))

    if compiler_mode == "single_pass":
        print(f"[AGENT 5] Single-pass mode: building concat from {total_panels} images...")
        concat_file = os.path.join(workspace_dir, "concat_images.txt")
        with open(concat_file, "w", encoding="utf-8") as f:
            f.write("ffconcat version 1.0\n")
            for panel, dur in zip(panels, panel_durations):
                rel = os.path.relpath(panel, workspace_dir).replace(chr(92), '/')
                f.write(f"file '{rel}'\n")
                f.write(f"duration {dur:.5f}\n")

        cmd = [
            "ffmpeg", "-y",
            "-f", "concat", "-safe", "0",
            "-i", concat_file,
            "-vf", vf_filter,
            "-c:v", v_codec,
            *nvenc_opts,
            "-r", str(fps),
            temp_concat_path
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        if result.returncode != 0:
            print(f"[AGENT 5] Single-pass failed ({result.stderr[-300:]}). Falling back to multi-clip mode...")
            compiler_mode = "multi_clip"

    ###########################################################################
    # MULTI-CLIP FALLBACK MODE: per-clip rendering + concat
    ###########################################################################
    if compiler_mode != "single_pass":
        print(f"[AGENT 5] Multi-clip mode: rendering {total_panels} clips...")
        temp_clips_dir = os.path.join(workspace_dir, "temp_clips")
        if os.path.exists(temp_clips_dir):
            shutil.rmtree(temp_clips_dir)
        os.makedirs(temp_clips_dir, exist_ok=True)

        checkpoint_path = os.path.join(workspace_dir, "clips_checkpoint.json")
        clip_paths = []

        if os.path.exists(checkpoint_path):
            try:
                with open(checkpoint_path) as f:
                    cp = json.load(f)
                clip_paths = [p["clip"] for p in cp["panels"]]
                all_exist = all(os.path.isfile(p) for p in clip_paths)
                if all_exist and len(clip_paths) == total_panels:
                    print(f"[AGENT 5] Resume: {len(clip_paths)} clips cached")
                else:
                    clip_paths = []
            except Exception:
                clip_paths = []

        if not clip_paths:
            max_workers = config.get("max_clip_workers", 2)
            print(f"[AGENT 5] Rendering {total_panels} clips ({max_workers} workers)...")
            clip_paths = [None] * total_panels

            def render_one_clip(i, panel, panel_dur):
                clip_name = f"clip_{str(i).zfill(3)}.mp4"
                clip_path = os.path.abspath(os.path.join(temp_clips_dir, clip_name))
                if os.path.isfile(clip_path) and os.path.getsize(clip_path) > 1000:
                    return clip_path
                cmd = ["ffmpeg", "-y", "-loop", "1", "-i", panel, "-vf", vf_filter, "-c:v", v_codec]
                if has_nvenc:
                    cmd += ["-pix_fmt", "yuv420p", "-preset", "p4", "-cq", "20"]
                else:
                    cmd += ["-pix_fmt", "yuv420p"]
                cmd += ["-t", f"{panel_dur:.3f}", "-r", str(fps), clip_path]
                result = subprocess.run(cmd, capture_output=True, text=True)
                if result.returncode != 0:
                    raise RuntimeError(f"FFmpeg panel {i} failed: {result.stderr[-300:]}")
                return clip_path

            with ThreadPoolExecutor(max_workers=max_workers) as ex:
                futs = {ex.submit(render_one_clip, i, panel, panel_durations[i]): i for i, panel in enumerate(panels)}
                for fut in as_completed(futs):
                    i = futs[fut]
                    clip_paths[i] = fut.result()
                    done = sum(1 for c in clip_paths if c is not None)
                    print(f"[AGENT 5] Panel {i+1}/{total_panels} rendered ({done}/{total_panels})")

            checkpoint_data = [
                {"index": i, "clip": clip_paths[i], "start": panel_timings[i][0], "end": panel_timings[i][1]}
                for i in range(total_panels)
            ]
            with open(checkpoint_path, "w") as f:
                json.dump({"cursor": cursor, "panels": checkpoint_data, "audio_duration": audio_duration}, f)

        concat_list_path = os.path.abspath(os.path.join(workspace_dir, "concat_list.txt"))
        with open(concat_list_path, "w", encoding="utf-8") as f:
            for p in clip_paths:
                rel_p = os.path.relpath(p, workspace_dir).replace(chr(92), '/')
                f.write(f"file '{rel_p}'\n")

        print("[AGENT 5] Concatenating clips...")
        result = subprocess.run([
            "ffmpeg", "-y", "-f", "concat", "-safe", "0",
            "-i", concat_list_path, "-c", "copy", temp_concat_path
        ], capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(f"FFmpeg concat failed: {result.stderr[-300:]}")

    ###########################################################################
    # Final Mix: Video + Subtitles + Narration + Scene Music
    ###########################################################################
    print("[AGENT 5] Building scene music mix...")

    scene_music_segments = {}
    for (start, end, cue_track) in panel_timings:
        if not cue_track:
            continue
        track_path = os.path.join(music_dir, cue_track) if not os.path.isabs(cue_track) else cue_track
        if not os.path.exists(track_path):
            print(f"[AGENT 5] Music cue not found: {track_path}, skipping.")
            continue
        if track_path not in scene_music_segments:
            scene_music_segments[track_path] = []
        scene_music_segments[track_path].append((start, end - start))

    input_args = ["-i", temp_concat_path, "-i", audio_file]
    track_input_idx = {}
    next_idx = 2
    for track_path in scene_music_segments:
        input_args += ["-i", track_path]
        track_input_idx[track_path] = next_idx
        next_idx += 1

    filter_parts = []

    if os.path.exists(subtitle_file):
        abs_sub = os.path.abspath(subtitle_file).replace("\\", "/")
        abs_sub = abs_sub.replace(":", "\\:")
        font_size = 24 if is_portrait else 18
        primary_color = "&H00C5FF" if is_portrait else "&HFFFFFF"
        outline = 3 if is_portrait else 2
        filter_parts.append(
            f"[0:v]subtitles='{abs_sub}':force_style='FontName=Arial,FontSize={font_size},"
            f"PrimaryColour={primary_color},OutlineColour=&H000000,Outline={outline},Shadow=1,Alignment=2'[vfinal]"
        )
        video_map = "[vfinal]"
    else:
        video_map = "0:v"

    audio_streams = ["[1:a]"]
    cue_labels = []
    cue_counter = 0

    for track_path, segments in scene_music_segments.items():
        tidx = track_input_idx[track_path]
        for (start_sec, dur_sec) in segments:
            delay_ms = int(start_sec * 1000)
            label = f"[cue{cue_counter}]"
            filter_parts.append(
                f"[{tidx}:a]atrim=duration={dur_sec:.3f},apad=whole_dur={dur_sec:.3f},"
                f"adelay={delay_ms}|{delay_ms},volume={bgm_vol}[cue{cue_counter}]"
            )
            cue_labels.append(label)
            cue_counter += 1

    if cue_labels:
        all_audio_inputs = "".join(audio_streams + cue_labels)
        n_inputs = 1 + len(cue_labels)
        filter_parts.append(
            f"{all_audio_inputs}amix=inputs={n_inputs}:duration=first:dropout_transition=0[aout]"
        )
        audio_map = "[aout]"
    else:
        audio_map = "1:a"

    final_cmd = ["ffmpeg", "-y", *input_args]
    if filter_parts:
        final_cmd += ["-filter_complex", "; ".join(filter_parts)]
    final_cmd += [
        "-map", video_map,
        "-map", audio_map,
        "-c:v", v_codec,
        *nvenc_opts,
        "-c:a", "aac",
        "-b:a", "192k",
        "-t", str(audio_duration),
        "-movflags", "+faststart",
        output_file
    ]

    print(f"[AGENT 5] Running final FFmpeg assembly ({v_codec})...")
    result = subprocess.run(final_cmd, capture_output=True, text=True)
    if result.returncode != 0:
        print("[AGENT 5] Final compile error:")
        print(result.stderr[-4000:])
        raise RuntimeError("FFmpeg final compile failed")

    ###########################################################################
    # Duration Validation
    ###########################################################################
    final_dur = get_audio_duration(output_file)
    diff_pct = abs(final_dur - audio_duration) / max(audio_duration, 0.1) * 100
    if diff_pct > 5:
        print(f"[AGENT 5] DURATION MISMATCH: video={final_dur:.1f}s vs audio={audio_duration:.1f}s ({diff_pct:.1f}%)")
    else:
        print(f"[AGENT 5] Duration OK: {final_dur:.1f}s (expected {audio_duration:.1f}s)")

    ###########################################################################
    # Cleanup
    ###########################################################################
    try:
        for f_path in [f for f in glob.glob(os.path.join(workspace_dir, "temp_*")) if os.path.isfile(f)]:
            os.remove(f_path)
        for f_path in [f for f in glob.glob(os.path.join(workspace_dir, "concat_*")) if os.path.isfile(f)]:
            os.remove(f_path)
        clips_dir = os.path.join(workspace_dir, "temp_clips")
        if os.path.isdir(clips_dir):
            shutil.rmtree(clips_dir)
    except Exception:
        pass

    size_mb = os.path.getsize(output_file) / (1024 * 1024)
    scene_cues_used = sum(len(v) for v in scene_music_segments.values())
    print(f"[AGENT 5] SUCCESS -> {output_file} ({size_mb:.1f} MB) | {scene_cues_used} music scene(s) | {final_dur:.1f}s")
    return output_file


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Compile final video")
    parser.add_argument("--panels", default=None)
    parser.add_argument("--audio",  default=None)
    parser.add_argument("--subtitles", default=None)
    parser.add_argument("--bgm",    default="input/bg_music.mp3")
    parser.add_argument("--output", default=None)
    args = parser.parse_args()
    run(panels_dir=args.panels, audio_file=args.audio, subtitle_file=args.subtitles,
        bgm_file=args.bgm, output_file=args.output)
