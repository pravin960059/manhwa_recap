"""
Split long audio into chunks, transcribe each with faster-whisper, merge SRT.
"""
import os, sys, glob, math, json, tempfile, subprocess, shutil
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agents.cuda_path_setup import inject_cuda_dlls
inject_cuda_dlls()
from faster_whisper import WhisperModel
from agents.common import get_workspace_dir

CHUNK_SEC = 300  # 5 min chunks

def format_timestamp(seconds):
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int((seconds % 1) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

def run(audio_file=None, output_file=None):
    workspace_dir = get_workspace_dir()
    if not audio_file:
        audio_file = os.path.join(workspace_dir, "narration.mp3")
    if not output_file:
        output_file = os.path.join(workspace_dir, "subtitles.srt")
    if os.path.exists(output_file) and os.path.getsize(output_file) > 10:
        print(f"[AGENT 4] Subtitles already generated at {output_file}. Skipping.")
        return output_file

    tmp = tempfile.mkdtemp(prefix="whisper_chunks_")
    try:
        print("[AGENT 4] Splitting audio into 5-min chunks...")
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "json", audio_file],
            capture_output=True, text=True, check=True)
        duration = float(json.loads(probe.stdout)["format"]["duration"])
        num_chunks = math.ceil(duration / CHUNK_SEC)
        print(f"[AGENT 4] Audio duration: {duration:.0f}s => {num_chunks} chunks")

        chunk_files = []
        for i in range(num_chunks):
            start = i * CHUNK_SEC
            out = os.path.join(tmp, f"chunk_{i:04d}.mp3")
            subprocess.run([
                "ffmpeg", "-y", "-ss", str(start), "-t", str(CHUNK_SEC),
                "-i", audio_file, "-c", "copy", out
            ], capture_output=True, check=True)
            chunk_files.append(out)

        print("[AGENT 4] Initializing WhisperModel...")
        try:
            model = WhisperModel("small", device="cuda", compute_type="float16")
        except Exception as e:
            print(f"[AGENT 4] GPU failed ({e}), trying CPU...")
            model = WhisperModel("small", device="cpu", compute_type="int8")

        all_segments = []
        subtitle_index = 1
        for cf in chunk_files:
            print(f"[AGENT 4] Transcribing {os.path.basename(cf)}...")
            try:
                segments, _ = model.transcribe(cf, beam_size=5, vad_filter=True)
                for seg in segments:
                    offset = chunk_files.index(cf) * CHUNK_SEC
                    all_segments.append({
                        "index": subtitle_index,
                        "start": seg.start + offset,
                        "end": seg.end + offset,
                        "text": seg.text.strip()
                    })
                    subtitle_index += 1
            except Exception as e:
                print(f"[AGENT 4] Chunk failed: {e}")

        srt_lines = []
        for s in all_segments:
            srt_lines.append(f"{s['index']}\n{format_timestamp(s['start'])} --> {format_timestamp(s['end'])}\n{s['text']}\n")

        os.makedirs(os.path.dirname(output_file), exist_ok=True)
        with open(output_file, "w", encoding="utf-8") as f:
            f.write("\n".join(srt_lines))
        print(f"[AGENT 4] Subtitles saved -> {output_file} ({len(all_segments)} segments)")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return output_file

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--audio", default=None)
    parser.add_argument("--output", default=None)
    args = parser.parse_args()
    run(audio_file=args.audio, output_file=args.output)
