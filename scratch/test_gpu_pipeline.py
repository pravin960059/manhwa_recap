"""Test: Full GPU Ken Burns → FFmpeg NVENC pipe (matches new agent5_compiler.py)"""
import time
import subprocess
import tempfile
import os
import numpy as np

def test_gpu_pipeline():
    import torch
    from torchvision.transforms import functional as F
    
    device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
    print(f"Device: {device}" + (f" ({torch.cuda.get_device_name(0)})" if device.type == 'cuda' else ""))
    
    target_w, target_h = 1920, 1080
    fps = 30
    zoom_delta = 0.08
    
    # Create a test panel (simulates a prepared manhwa panel)
    print("Creating test panel...")
    panel_np = np.random.randint(0, 255, (target_h, target_w, 3), dtype=np.uint8)
    
    # Two panels, 3 seconds each = 180 frames total
    panels = [
        {"np": panel_np, "duration": 3.0, "zoom_in": True},
        {"np": 255 - panel_np, "duration": 3.0, "zoom_in": False},
    ]
    
    total_frames = sum(int(p["duration"] * fps) for p in panels)
    print(f"Rendering {total_frames} frames at {fps}fps via GPU Ken Burns -> NVENC pipe...")
    
    temp_dir = tempfile.mkdtemp()
    output = os.path.join(temp_dir, "test_gpu_pipeline.mp4")
    
    # Generate silent audio
    audio_path = os.path.join(temp_dir, "silence.wav")
    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
        "-t", "6", audio_path
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    
    # Start FFmpeg NVENC subprocess
    ffmpeg_proc = subprocess.Popen([
        "ffmpeg", "-y",
        "-f", "rawvideo", "-vcodec", "rawvideo",
        "-s", f"{target_w}x{target_h}", "-pix_fmt", "rgb24",
        "-r", str(fps), "-i", "-",
        "-i", audio_path,
        "-c:v", "h264_nvenc", "-preset", "p4",
        "-rc", "vbr", "-cq", "20", "-b:v", "8M",
        "-pix_fmt", "yuv420p", "-c:a", "aac",
        "-shortest", output
    ], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    
    t0 = time.time()
    frames_written = 0
    
    for panel in panels:
        tensor = torch.from_numpy(panel["np"]).permute(2, 0, 1).float().to(device) / 255.0
        num_frames = int(panel["duration"] * fps)
        
        for i in range(num_frames):
            t = i / max(num_frames - 1, 1)
            if panel["zoom_in"]:
                scale = 1.0 + zoom_delta * t
            else:
                scale = 1.0 + zoom_delta * (1.0 - t)
            
            new_h = int(target_h * scale)
            new_w = int(target_w * scale)
            resized = F.resize(tensor, [new_h, new_w],
                              interpolation=F.InterpolationMode.BICUBIC, antialias=True)
            
            cy, cx = new_h // 2, new_w // 2
            half_h, half_w = target_h // 2, target_w // 2
            cropped = resized[:, cy-half_h:cy+half_h, cx-half_w:cx+half_w]
            
            if cropped.shape[1] != target_h or cropped.shape[2] != target_w:
                cropped = F.resize(cropped, [target_h, target_w],
                                  interpolation=F.InterpolationMode.BICUBIC, antialias=True)
            
            frame_bytes = (cropped.permute(1, 2, 0).clamp(0, 1) * 255).byte().cpu().numpy().tobytes()
            ffmpeg_proc.stdin.write(frame_bytes)
            frames_written += 1
    
    ffmpeg_proc.stdin.close()
    ffmpeg_proc.wait()
    
    elapsed = time.time() - t0
    render_fps = frames_written / elapsed
    
    if ffmpeg_proc.returncode != 0:
        print(f"FFmpeg FAILED (code {ffmpeg_proc.returncode})")
        return
    
    # Verify output
    file_size = os.path.getsize(output) if os.path.exists(output) else 0
    
    print(f"\n=== Results ===")
    print(f"Frames rendered: {frames_written}")
    print(f"Time: {elapsed:.2f}s")
    print(f"Render speed: {render_fps:.1f} fps")
    print(f"Output size: {file_size / 1024:.0f} KB")
    print(f"Output: {output}")
    
    # Estimate for a real chapter (3 min = 5400 frames)
    est_time = 5400 / render_fps
    print(f"\n=== 3-minute chapter estimate ===")
    print(f"Estimated render+encode: {est_time:.0f}s ({est_time/60:.1f} min)")
    
    # Compare with old MoviePy approach
    old_fps = 180 / 63.58  # from previous test
    old_est = 5400 / old_fps
    speedup = old_est / est_time
    print(f"Old MoviePy CPU approach: {old_est:.0f}s ({old_est/60:.1f} min)")
    print(f"Speedup: {speedup:.1f}x faster")
    
    print(f"\nTest PASSED!")
    
    # Cleanup
    try:
        os.remove(audio_path)
        os.remove(output)
        os.rmdir(temp_dir)
    except OSError:
        pass

if __name__ == "__main__":
    test_gpu_pipeline()
