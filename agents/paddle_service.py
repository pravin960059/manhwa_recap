import sys
import json
import os

class NumpyEncoder(json.JSONEncoder):
    def default(self, obj):
        import numpy as np
        if isinstance(obj, np.floating):
            return float(obj)
        if isinstance(obj, np.integer):
            return int(obj)
        if isinstance(obj, np.ndarray):
            return obj.tolist()
        return super().default(obj)

def main():
    try:
        # Hide CUDA from Paddle to avoid torch/paddle DLL conflicts on Windows
        os.environ["CUDA_VISIBLE_DEVICES"] = ""
        os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"
        from paddleocr import PaddleOCR
        import logging
        logging.getLogger().setLevel(logging.ERROR)
        
        reader = PaddleOCR(lang='en')
        print("READY", flush=True)
    except Exception as e:
        print(f"ERROR: {e}", flush=True)
        sys.exit(1)

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        if line == "EXIT":
            break
        try:
            req = json.loads(line)
            image_path = req["image_path"]
            res = reader.predict(image_path)
            print(json.dumps({"status": "ok", "result": res}, cls=NumpyEncoder), flush=True)
        except Exception as e:
            print(json.dumps({"status": "error", "error": str(e)}), flush=True)

if __name__ == "__main__":
    main()
