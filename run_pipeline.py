"""
MASTER PIPELINE RUNNER
Usage: python run_pipeline.py --pdf input/source.pdf
"""

import argparse
import sys
import os
import time
import shutil

def main():
    parser = argparse.ArgumentParser(description="Manhwa Video Factory Pipeline")
    parser.add_argument("--pdf", required=True, help="Path to input manhwa PDF")
    parser.add_argument("--skip-ocr", action="store_true", help="Skip extraction if panels already exist")
    parser.add_argument("--skip-script", action="store_true", help="Skip NIM script if final_script.txt exists")
    parser.add_argument("--shorts", action="store_true", help="Output 9:16 vertical format for Shorts")
    args = parser.parse_args()

    if not os.path.exists(args.pdf):
        print(f"ERROR: PDF not found at {args.pdf}")
        sys.exit(1)

    start_time = time.time()
    
    print("\n" + "="*50)
    print("  MANHWA VIDEO FACTORY — STARTING PIPELINE")
    print("="*50 + "\n")

    # If Shorts mode, update config
    if args.shorts:
        import json
        with open("config/settings.json", "r+") as f:
            config = json.load(f)
            config["video_resolution"] = "1080x1920"
            config["video_format"] = "shorts"
            f.seek(0)
            json.dump(config, f, indent=2)
            f.truncate()
        print("[CONFIG] Switched to Shorts mode (9:16 vertical)")

    # Clean workspace (unless skipping)
    if not args.skip_ocr:
        if os.path.exists("workspace/panels"):
            shutil.rmtree("workspace/panels")
        os.makedirs("workspace/panels", exist_ok=True)

    from agents import agent1_extractor, agent2_scriptwriter, agent3_voice, agent4_subtitles, agent5_compiler

    # AGENT 1
    if not args.skip_ocr:
        panels, ocr_file = agent1_extractor.run(args.pdf)
    else:
        print("[SKIP] Using existing panels and OCR")

    # AGENT 2
    if not args.skip_script:
        script_file = agent2_scriptwriter.run()
    else:
        print("[SKIP] Using existing script")

    # AGENT 3
    agent3_voice.run()

    # AGENT 4
    agent4_subtitles.run()

    # AGENT 5
    agent5_compiler.run()

    elapsed = time.time() - start_time
    print(f"\n{'='*50}")
    print(f"  PIPELINE COMPLETE in {elapsed/60:.1f} minutes")
    print(f"  Video ready: output/final_video.mp4")
    print(f"{'='*50}\n")

if __name__ == "__main__":
    main()
