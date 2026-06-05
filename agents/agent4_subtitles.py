"""
AGENT 4: Whisper Subtitle Generator
- Transcribes narration.mp3 → subtitles.srt (frame-accurate timestamps)
- Uses faster-whisper (local, no API cost)
"""

import os
import sys

# Dynamic DLL path injection for faster-whisper/ctranslate2 on Windows
if sys.platform == "win32":
    import site
    try:
        paths = site.getsitepackages()
        try:
            paths.append(site.getusersitepackages())
        except AttributeError:
            pass
            
        for path in paths:
            cublas_bin = os.path.join(path, "nvidia", "cublas", "bin")
            cudnn_bin = os.path.join(path, "nvidia", "cudnn", "bin")
            nvrtc_bin = os.path.join(path, "nvidia", "cuda_nvrtc", "bin")
            
            # Prepend to PATH and add to DLL directory
            for bin_dir in [cublas_bin, cudnn_bin, nvrtc_bin]:
                if os.path.exists(bin_dir):
                    if bin_dir not in os.environ["PATH"]:
                        os.environ["PATH"] = bin_dir + os.path.pathsep + os.environ["PATH"]
                    os.add_dll_directory(bin_dir)
    except Exception as e:
        print(f"[AGENT 4] Warning: Failed to inject Nvidia DLL directories: {e}")

from faster_whisper import WhisperModel

def format_timestamp(seconds: float) -> str:
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int((seconds % 1) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

def run(audio_file: str = "workspace/narration.mp3", output_file: str = "workspace/subtitles.srt"):
    print("[AGENT 4] Generating subtitles with Whisper...")
    
    # Ensure parent directory exists
    os.makedirs(os.path.dirname(output_file), exist_ok=True)
    
    # Try using CUDA (GPU) if available, otherwise fallback to CPU
    try:
        print("[AGENT 4] Initializing WhisperModel on CUDA...")
        model = WhisperModel("small", device="cuda", compute_type="float16")
    except Exception as e:
        print(f"[AGENT 4] GPU initialization failed ({e}). Running on CPU...")
        model = WhisperModel("small", device="cpu", compute_type="int8")
    
    segments, info = model.transcribe(audio_file, beam_size=5)
    
    srt_lines = []
    for i, segment in enumerate(segments, start=1):
        start = format_timestamp(segment.start)
        end = format_timestamp(segment.end)
        text = segment.text.strip()
        srt_lines.append(f"{i}\n{start} --> {end}\n{text}\n")
    
    with open(output_file, "w", encoding="utf-8") as f:
        f.write("\n".join(srt_lines))
    
    print(f"[AGENT 4] Subtitles saved → {output_file}")
    return output_file

if __name__ == "__main__":
    run()
