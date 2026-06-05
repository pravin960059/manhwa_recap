"""
Manhwa Video Factory verification script.
Generates a mock PDF and runs the pipeline step-by-step to check for errors.
"""

import os
import fitz  # PyMuPDF
import json

def create_mock_pdf(pdf_path: str = "input/source.pdf"):
    print("[TEST] Creating mock PDF file...")
    os.makedirs(os.path.dirname(pdf_path), exist_ok=True)
    
    doc = fitz.open()
    # Create page 1
    page1 = doc.new_page(width=600, height=800)
    # Add drawing box to simulate a comic panel border
    rect1 = fitz.Rect(50, 50, 550, 750)
    shape = page1.new_shape()
    shape.draw_rect(rect1)
    shape.finish(color=(0, 0, 0), width=3)
    shape.commit()
    
    # Insert some dialogue text
    text_rect = fitz.Rect(100, 200, 500, 400)
    page1.insert_textbox(
        text_rect,
        "Arthur Pendragon: 'I will find the holy sword and protect my kingdom! No matter what happens!'\n"
        "Narrator: The legend begins now.",
        fontsize=18,
        align=fitz.TEXT_ALIGN_CENTER
    )
    
    doc.save(pdf_path)
    doc.close()
    print(f"[TEST] Mock PDF saved to {pdf_path}")

def run_tests():
    print("==================================================")
    print("  VERIFYING MANHWA VIDEO FACTORY PIPELINE")
    print("==================================================")
    
    # 1. Create source PDF
    create_mock_pdf()
    
    # Load config and override api key if environment variable is set
    config_path = "config/settings.json"
    with open(config_path, "r") as f:
        config = json.load(f)
        
    api_key = os.environ.get("NVIDIA_API_KEY") or os.environ.get("NIM_API_KEY")
    if api_key:
        print("[TEST] Loaded NVIDIA_API_KEY from environment variables.")
        config["nim_api_key"] = api_key
        with open(config_path, "w") as f:
            json.dump(config, f, indent=2)
            
    # Import agents
    from agents import agent1_extractor, agent2_scriptwriter, agent3_voice, agent4_subtitles, agent5_compiler
    
    # --- TEST 1: Agent 1 (EasyOCR) ---
    print("\n--- TEST 1: Running Agent 1 (EasyOCR) ---")
    config["ocr_engine"] = "easyocr"
    with open(config_path, "w") as f:
        json.dump(config, f, indent=2)
    panels, ocr_file = agent1_extractor.run("input/source.pdf")
    assert len(panels) == 1, "Should extract exactly 1 panel"
    print("[TEST 1] EasyOCR SUCCESS!")
    
    # --- TEST 2: Agent 1 (OCR 3.0 Vision VLM) ---
    print("\n--- TEST 2: Running Agent 1 (OCR 3.0 VLM) ---")
    if not api_key or api_key == "YOUR_NVIDIA_NIM_API_KEY_HERE":
        print("[TEST 2] Skipping OCR 3.0 test (API key not set).")
    else:
        config["ocr_engine"] = "nvidia-vision"
        with open(config_path, "w") as f:
            json.dump(config, f, indent=2)
        try:
            panels, ocr_file = agent1_extractor.run("input/source.pdf")
            print("[TEST 2] OCR 3.0 (Nvidia Vision) SUCCESS!")
        except Exception as e:
            print(f"[TEST 2] OCR 3.0 FAILED: {e}")
            
    # Reset back to easyocr for safety
    config["ocr_engine"] = "easyocr"
    with open(config_path, "w") as f:
        json.dump(config, f, indent=2)
        
    # --- TEST 3: Agent 2 (NIM Scriptwriter) ---
    print("\n--- TEST 3: Running Agent 2 (NIM Scriptwriter) ---")
    if not api_key or api_key == "YOUR_NVIDIA_NIM_API_KEY_HERE":
        print("[TEST 3] Skipping Scriptwriter test (API key not set).")
        # Write a dummy script for downstream tests
        os.makedirs("workspace", exist_ok=True)
        with open("workspace/final_script.txt", "w", encoding="utf-8") as f:
            f.write("Arthur has sworn to find the legendary holy sword and protect his kingdom. The long, perilous journey starts here.")
    else:
        try:
            script_file = agent2_scriptwriter.run()
            with open(script_file, "r", encoding="utf-8") as f:
                print(f"[TEST 3] Generated script:\n{f.read()}")
            print("[TEST 3] NIM Scriptwriter SUCCESS!")
        except Exception as e:
            print(f"[TEST 3] NIM Scriptwriter FAILED: {e}")
            # Write a dummy script for downstream tests
            with open("workspace/final_script.txt", "w", encoding="utf-8") as f:
                f.write("Arthur has sworn to find the legendary holy sword and protect his kingdom. The long, perilous journey starts here.")
                
    # --- TEST 4: Agent 3 (Edge-TTS) ---
    print("\n--- TEST 4: Running Agent 3 (Edge-TTS) ---")
    try:
        voice_file = agent3_voice.run()
        assert os.path.exists(voice_file), "Narration audio file was not generated"
        print("[TEST 4] Edge-TTS Voice Generator SUCCESS!")
    except Exception as e:
        print(f"[TEST 4] Edge-TTS Voice Generator FAILED: {e}")
        
    # --- TEST 5: Agent 4 (Whisper Subtitles) ---
    print("\n--- TEST 5: Running Agent 4 (Whisper Subtitles) ---")
    try:
        # To speed up the test on CPU, we will override device and compute type if needed in agent4
        sub_file = agent4_subtitles.run()
        assert os.path.exists(sub_file), "Subtitle file was not generated"
        with open(sub_file, "r", encoding="utf-8") as f:
            print(f"[TEST 5] Subtitles output:\n{f.read()}")
        print("[TEST 5] Whisper Subtitle Generator SUCCESS!")
    except Exception as e:
        print(f"[TEST 5] Whisper Subtitle Generator FAILED: {e}")
        
    # --- TEST 6: Agent 5 (Compiler / FFmpeg) ---
    print("\n--- TEST 6: Running Agent 5 (Compiler / FFmpeg) ---")
    try:
        video_file = agent5_compiler.run()
        assert os.path.exists(video_file), "Final video file was not compiled"
        print(f"[TEST 6] Video compiled successfully at {video_file}!")
        print("[TEST 6] FFmpeg Video Compiler SUCCESS!")
    except Exception as e:
        print(f"[TEST 6] FFmpeg Video Compiler FAILED: {e}")
        
    print("\n==================================================")
    print("  VERIFICATION COMPLETE")
    print("==================================================")

if __name__ == "__main__":
    run_tests()
