import sys
import json
import os

class NumpyEncoder(json.JSONEncoder):
    def default(self, obj):
        import numpy as np
        if isinstance(obj, (np.floating,)):
            return float(obj)
        if isinstance(obj, (np.integer,)):
            return int(obj)
        if isinstance(obj, np.ndarray):
            return obj.tolist()
        return super().default(obj)

def main():
    try:
        os.environ["CUDA_VISIBLE_DEVICES"] = ""
        import easyocr
        import logging
        logging.getLogger().setLevel(logging.ERROR)
        reader = easyocr.Reader(["en"], gpu=False)
        print("READY", flush=True)
    except Exception as e:
        print(json.dumps({"status": "fatal", "error": str(e)}), flush=True)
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
            easy_result = reader.readtext(image_path)
            pad_result = []
            for entry in easy_result:
                pts, text, conf = entry
                x1 = min(p[0] for p in pts)
                y1 = min(p[1] for p in pts)
                x2 = max(p[0] for p in pts)
                y2 = max(p[1] for p in pts)
                pad_result.append([[x1, y1, x2, y2], [str(text), float(conf)]])
            response = json.dumps({"status": "ok", "result": pad_result}, cls=NumpyEncoder)
            sys.stdout.write(response + "\n")
            sys.stdout.flush()
        except Exception as e:
            err_msg = json.dumps({"status": "error", "error": str(e)})
            sys.stdout.write(err_msg + "\n")
            sys.stdout.flush()

if __name__ == "__main__":
    main()
