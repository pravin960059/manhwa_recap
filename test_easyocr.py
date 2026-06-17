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
proc.stdin.write(json.dumps({"image_path": "nonexistent.png"}) + "\n")
proc.stdin.flush()

# Read response
resp = proc.stdout.readline().strip()
print(f"Response: {resp}")

# Exit
proc.stdin.write("EXIT\n")
proc.stdin.flush()
proc.wait(timeout=5)