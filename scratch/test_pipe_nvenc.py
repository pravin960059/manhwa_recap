"""Quick test: MoviePy write_videofile with h264_nvenc direct pipe."""
import time
import numpy as np
from moviepy.editor import ImageClip, concatenate_videoclips

print("Creating test clip from numpy array (no disk image)...")
# Simulate a panel: 1920x1080 gradient image
img = np.zeros((1080, 1920, 3), dtype=np.uint8)
img[:, :, 0] = np.linspace(0, 255, 1920, dtype=np.uint8)  # Red gradient
img[:, :, 1] = np.linspace(0, 128, 1080, dtype=np.uint8).reshape(-1, 1)  # Green gradient

clip1 = ImageClip(img).set_duration(3).resize(lambda t: 1 + 0.08 * (t / 3))
clip1 = clip1.crop(x_center=960, y_center=540, width=1920, height=1080)

clip2 = ImageClip(255 - img).set_duration(3).resize(lambda t: 1.08 - 0.08 * (t / 3))
clip2 = clip2.crop(x_center=960, y_center=540, width=1920, height=1080)

final = concatenate_videoclips([clip1, clip2], method="compose")

print("Testing MoviePy -> NVENC direct pipe...")
t0 = time.time()
final.write_videofile(
    "scratch/test_pipe_nvenc.mp4",
    fps=30,
    codec="h264_nvenc",
    audio_codec="aac",
    preset="fast",
    ffmpeg_params=[
        "-pix_fmt", "yuv420p",
        "-rc", "vbr",
        "-cq", "20",
        "-b:v", "8M",
        "-maxrate", "12M",
        "-bufsize", "16M",
        "-profile:v", "high",
    ],
    logger=None,
)
elapsed = time.time() - t0
print(f"NVENC pipe encode took: {elapsed:.2f}s for 6s@30fps (180 frames)")
print("Test passed!")
