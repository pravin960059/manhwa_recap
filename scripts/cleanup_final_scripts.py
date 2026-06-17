"""
cleanup_final_scripts.py
Strips panel markers, skip lines, and trailing commentary from final_scripts.
"""

import re
import os
import sys
import glob

COMMENTARY_KEYWORDS = [
    "Bro ", "MC ", "Yo,", "Plot ", "Spoiler:", "Red flag",
    "Sir ", "The ultimate", "This is the most", "Knights are",
    "Oh no", "System update", "And thus", "Lowkey", "At this",
    "this is the part where", "when your", "bro's", "mc's",
    "plot twist", "plot armor", "mc logic",
]

EMOJI_PATTERN = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U00002B50\U0001F900-\U0001F9FF\U0000200D\uFE0F]"
)

def has_emoji(text: str) -> bool:
    return bool(EMOJI_PATTERN.search(text))


def is_commentary_line(text: str) -> bool:
    stripped = text.strip().rstrip(".")
    if not (stripped.startswith("(") or stripped.startswith("（")):
        return False
    inner = stripped[1:]
    if not inner:
        return False
    if has_emoji(inner):
        return True
    for kw in COMMENTARY_KEYWORDS:
        if inner.lower().startswith(kw.lower()):
            return True
    return False


def strip_trailing_commentary(line: str) -> str:
    if not line.strip():
        return line
    idx = line.rfind("(")
    if idx == -1:
        idx = line.rfind("（")
    if idx == -1:
        return line
    candidate = line[idx:]
    if is_commentary_line(candidate):
        before = line[:idx].rstrip()
        if before.endswith(".") or before.endswith("!"):
            pass
        before = before.rstrip()
        if before:
            return before + "\n"
        return "\n"
    return line


def cleanup_script(text: str) -> str:
    lines = text.split("\n")
    result = []

    for raw_line in lines:
        line = raw_line

        # Remove lines containing (Skip: or (SKIP:
        if re.search(r"\([Ss][Kk][Ii][Pp]\s*:", line):
            continue

        # Remove standalone ---END--- lines
        if line.strip() == "---END---":
            continue

        # Strip leading [PANEL X] prefix from content lines
        line = re.sub(r"^\[PANEL\s+\d+\]\s*", "", line)

        # Remove trailing commentary
        line = strip_trailing_commentary(line)

        # Skip lines that are now empty (were just panel markers)
        if not line.strip():
            result.append("")
            continue

        result.append(line)

    out = "\n".join(result)

    # Collapse multiple blank lines into one
    out = re.sub(r"\n{3,}", "\n\n", out)

    # Strip leading/trailing whitespace
    out = out.strip() + "\n"

    return out


def main():
    project = "eternally-regressing-knight"
    base = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "workspace", "projects", project
    )

    for ch in range(1, 4):
        script_path = os.path.join(base, f"chapter_{ch}", "final_script.txt")
        if not os.path.exists(script_path):
            print(f"[SKIP] {script_path} not found")
            continue

        with open(script_path, "r", encoding="utf-8") as f:
            original = f.read()

        cleaned = cleanup_script(original)

        backup = script_path + ".bak"
        os.rename(script_path, backup)

        with open(script_path, "w", encoding="utf-8") as f:
            f.write(cleaned)

        orig_lines = len(original.strip().split("\n"))
        clean_lines = len(cleaned.strip().split("\n"))
        print(f"[OK] chapter_{ch}: {orig_lines} lines -> {clean_lines} lines (backup at {backup})")


if __name__ == "__main__":
    main()
