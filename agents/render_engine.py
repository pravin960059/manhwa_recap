"""
Video Render and Assembly Engine for Manhwa Recap Pipeline.
Implements Section 9 of the Technical Plan (Nov 24, 2026).

Eliminates FFmpeg zoompan jitter defect entirely:
1. Python Virtual Camera per frame:
   - Sub-pixel floating-point camera windows (start -> end).
   - Smootherstep easing: e(tau) = 6*tau^5 - 15*tau^4 + 10*tau^3.
   - Log-space scale interpolation: s(t) = s_0 * (s_1 / s_0)^e(tau).
   - OpenCV warpAffine resampling (Lanczos for zoom in, Area for zoom out).
   - Automatic second-difference smoothness test (auto-softens move on spike).
   - Raw BGR pipe to FFmpeg stdin.
2. Modular Cacheable Pieces:
   - Every shot clip is cached in SQLite `render_clips` by (shot_id, input_hash, profile).
   - Crash or edit re-renders only changed shots.
3. Fast Concat Demuxer:
   - Joins clips with FFmpeg `-c copy` (zero quality loss, instant assembly).
"""

import os
import json
import logging
import subprocess
from pathlib import Path
from typing import Dict, List, Optional, Any, Tuple

from agents.unified_database import get_db_connection, compute_hash, DEFAULT_DB_PATH
from agents.virtual_camera import (
    render_shot_clip,
    plan_camera_path,
    check_camera_smoothness,
    smootherstep,
    interpolate_camera_window
)

log = logging.getLogger("render_engine")


class RenderEngine:
    """
    Coordinates shot rendering, cache management via SQLite render_clips,
    smoothness verification, and lossless FFmpeg concat assembly.
    """
    def __init__(
        self,
        db_path: str = DEFAULT_DB_PATH,
        clips_dir: str = "workspace/clips",
        ffmpeg_exe: str = "ffmpeg",
        out_w: int = 1920,
        out_h: int = 1080,
        fps: int = 30
    ):
        self.db_path = db_path
        self.clips_dir = clips_dir
        self.ffmpeg_exe = ffmpeg_exe
        self.out_w = out_w
        self.out_h = out_h
        self.fps = fps
        os.makedirs(clips_dir, exist_ok=True)

    def render_single_shot(
        self,
        shot_id: str,
        image_path: str,
        audio_path: Optional[str],
        duration_s: float,
        profile: str = "standard",
        overlays: Optional[List[Any]] = None
    ) -> Dict[str, Any]:
        """
        Renders an individual shot clip with caching and smoothness verification.
        """
        # Compute input hash for caching
        img_stat = os.path.getmtime(image_path) if os.path.exists(image_path) else 0
        audio_stat = os.path.getmtime(audio_path) if (audio_path and os.path.exists(audio_path)) else 0
        ov_key = len(overlays) if overlays else 0
        input_data = f"{image_path}_{img_stat}_{audio_path}_{audio_stat}_{duration_s:.3f}_{profile}_{self.out_w}x{self.out_h}_{ov_key}_hybrid_v2"
        input_hash = compute_hash(input_data)[:12]
        
        clip_filename = f"clip_{shot_id}_{input_hash}.mp4"
        out_clip_path = os.path.join(self.clips_dir, clip_filename)

        # Check SQLite Cache
        conn = get_db_connection(self.db_path)
        existing = conn.execute(
            "SELECT id, path, qa_json FROM render_clips WHERE shot_id = ? AND input_hash = ? AND profile = ?",
            (shot_id, input_hash, profile)
        ).fetchone()

        if existing and os.path.exists(existing["path"]):
            conn.close()
            qa_dict = json.loads(existing["qa_json"]) if existing["qa_json"] else {}
            return {
                "clip_id": existing["id"],
                "path": existing["path"],
                "cached": True,
                "qa": qa_dict
            }

        # Render clip using Virtual Camera
        render_stats = render_shot_clip(
            image_path=image_path,
            audio_path=audio_path,
            out_video_path=out_clip_path,
            duration_s=duration_s,
            ffmpeg_exe=self.ffmpeg_exe,
            out_w=self.out_w,
            out_h=self.out_h,
            fps=self.fps,
            profile=profile,
            overlays=overlays
        )

        qa_data = {
            "peak_pos_accel": render_stats["peak_pos_accel"],
            "is_smooth": render_stats["is_smooth"],
            "frames": render_stats["frames"],
            "duration_s": render_stats["duration_s"]
        }

        # Cache into SQLite render_clips table
        clip_id = f"render_{shot_id}_{input_hash}"
        conn.execute("""
            INSERT OR REPLACE INTO render_clips (id, shot_id, input_hash, profile, path, qa_json)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (clip_id, shot_id, input_hash, profile, out_clip_path, json.dumps(qa_data)))
        conn.commit()
        conn.close()

        return {
            "clip_id": clip_id,
            "path": out_clip_path,
            "cached": False,
            "qa": qa_data
        }

    @staticmethod
    def _find_or_create_bgm(clips_dir: str) -> str:
        """Finds a non-silent music file in assets/music or generates a soft ambient pad."""
        import glob
        for ext in ("*.mp3", "*.wav"):
            for p in glob.glob(os.path.join("assets", "music", "**", ext), recursive=True):
                if "silence" not in p.lower() and os.path.getsize(p) > 20000:
                    return p
        pad_path = os.path.join(clips_dir, "_ambient_bgm_pad.wav")
        if not os.path.exists(pad_path):
            import numpy as np
            import soundfile as sf
            sr = 24000
            dur = 16.0
            t = np.linspace(0, dur, int(sr * dur), endpoint=False)
            # Warm minor-9th ambient pad (A2=110, E3=164.8, C4=261.6, B3=246.9)
            pad = (
                0.35 * np.sin(2 * np.pi * 110.0 * t)
                + 0.25 * np.sin(2 * np.pi * 164.81 * t)
                + 0.20 * np.sin(2 * np.pi * 246.94 * t)
                + 0.15 * np.sin(2 * np.pi * 261.63 * t)
            )
            # Slow breathing LFO + seamless loop fade
            lfo = 0.75 + 0.25 * np.sin(2 * np.pi * 0.125 * t)
            pad = (pad * lfo * 0.25).astype(np.float32)
            fade = int(0.5 * sr)
            pad[:fade] *= np.linspace(0, 1, fade, dtype=np.float32)
            pad[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
            sf.write(pad_path, pad, sr)
        return pad_path

    def assemble_chapter_video(
        self,
        clip_paths: List[str],
        output_mp4: str,
        ass_subtitle_path: Optional[str] = None,
        enable_bgm_ducking: bool = False,
        bgm_path: Optional[str] = None
    ) -> str:
        """
        Concatenates shot clips using FFmpeg concat demuxer.
        If subtitles provided, burns them in a final pass.
        If enable_bgm_ducking=True, mixes soft ambient BGM under the -14 LUFS narration.
        """
        if not clip_paths:
            raise ValueError("No clip paths provided for video assembly.")

        os.makedirs(os.path.dirname(output_mp4) if os.path.dirname(output_mp4) else ".", exist_ok=True)
        concat_txt = os.path.join(self.clips_dir, f"_concat_{compute_hash(output_mp4)[:8]}.txt")

        with open(concat_txt, "w", encoding="utf-8") as f:
            for p in clip_paths:
                clean_p = os.path.abspath(p).replace("\\", "/")
                f.write(f"file '{clean_p}'\n")

        temp_concat_out = output_mp4 + ".concat.mp4"
        cmd = [
            self.ffmpeg_exe, "-y",
            "-f", "concat",
            "-safe", "0",
            "-i", concat_txt,
            "-c", "copy",
            temp_concat_out
        ]

        try:
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True)
        except subprocess.CalledProcessError as e:
            # Fallback if stream copy encounters parameter mismatches
            log.warning(f"Fast stream-copy concat failed ({e.stderr[:200]}), re-encoding with libx264...")
            cmd_reenc = [
                self.ffmpeg_exe, "-y",
                "-f", "concat",
                "-safe", "0",
                "-i", concat_txt,
                "-c:v", "libx264", "-crf", "18", "-preset", "veryfast",
                "-c:a", "aac", "-b:a", "192k",
                temp_concat_out
            ]
            subprocess.run(cmd_reenc, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True)
        finally:
            if os.path.exists(concat_txt):
                try:
                    os.remove(concat_txt)
                except Exception:
                    pass

        # Subtitle pass if needed
        if ass_subtitle_path and os.path.exists(ass_subtitle_path):
            clean_ass = os.path.abspath(ass_subtitle_path).replace("\\", "/").replace(":", "\\:")
            sub_cmd = [
                self.ffmpeg_exe, "-y",
                "-i", temp_concat_out,
                "-vf", f"subtitles='{clean_ass}'",
                "-c:v", "libx264", "-crf", "18", "-preset", "veryfast",
                "-c:a", "copy",
                output_mp4
            ]
            subprocess.run(sub_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True)
            if os.path.exists(temp_concat_out):
                os.remove(temp_concat_out)
        else:
            if os.path.exists(output_mp4):
                os.remove(output_mp4)
            os.rename(temp_concat_out, output_mp4)

        # Optional BGM mixing pass (stream-copy video, mix ducked ambient pad under voice)
        if enable_bgm_ducking:
            chosen_bgm = bgm_path if (bgm_path and os.path.exists(bgm_path)) else self._find_or_create_bgm(self.clips_dir)
            bgm_tmp = output_mp4 + ".bgm.mp4"
            mix_cmd = [
                self.ffmpeg_exe, "-y",
                "-i", output_mp4,
                "-stream_loop", "-1", "-i", chosen_bgm,
                "-filter_complex", "[1:a]volume=0.14[bgm];[0:a][bgm]amix=inputs=2:duration=first:dropout_transition=2[aout]",
                "-map", "0:v", "-map", "[aout]",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                bgm_tmp
            ]
            try:
                subprocess.run(mix_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True)
                os.replace(bgm_tmp, output_mp4)
            except Exception as e:
                log.warning(f"BGM mixing failed ({e}), keeping voice-only audio.")
                if os.path.exists(bgm_tmp):
                    os.remove(bgm_tmp)

        log.info(f"Chapter video successfully assembled: {output_mp4}")
        return output_mp4
