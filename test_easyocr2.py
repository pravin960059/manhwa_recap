import json
import subprocess
import sys

proc = subprocess.Popen(
    [sys.executable, "agents/easyocr_service.py"],
    stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
    text=True,
    bufsize=1
)

# Wait for READY
while True:
    line = proc.stdout.readline().strip()
    if not line:
        break
    if line == "READY":
        print("READY received")
        break
    else:
        print(f"[OCR Worker] {line}")

# Send test request
img_path = r"E:\cp_projects\manhwa\workspace\projects\Infinite Mage\chapter_1\scraped\panel_0001.jpg"
proc.stdin.write(json.dumps({"image_path": img_path}) + "\n")
proc.stdin.flush()

# Read response
resp = proc.stdout.readline().strip()
print(f"Response: {resp[:200]}...")

# Exit
proc.stdin.write("EXIT\n")
proc.stdin.flush()
proc.wait(timeout=5)