from moviepy.editor import ColorClip
import time

print("Creating clip...")
clip = ColorClip(size=(640, 360), color=(255, 0, 0), duration=5)

print("Starting CPU Encoding (libx264)...")
t0 = time.time()
clip.write_videofile("test_cpu.mp4", fps=24, codec="libx264", logger=None)
print(f"CPU Encoding took: {time.time() - t0:.2f}s\n")

print("Starting GPU Encoding (h264_nvenc)...")
t0 = time.time()
clip.write_videofile("test_gpu.mp4", fps=24, codec="h264_nvenc", logger=None)
print(f"GPU Encoding took: {time.time() - t0:.2f}s\n")

print("Test complete!")
