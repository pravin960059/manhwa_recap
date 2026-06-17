with open(r'E:\cp_projects\manhwa\agents\agent1_extractor.py', 'r') as f:
    content = f.read()

old = 'from agents.common import load_config, get_workspace_dir, get_api_key\n\n\n\nclass EasyOCRClient:'
new = 'from agents.common import load_config, get_workspace_dir, get_api_key\n\n\n_yolo_model = None\n\n\ndef get_yolo_model():\n    global _yolo_model\n    if _yolo_model is None:\n        _yolo_model = YOLO("ogkalu/comic-segment-yolov8m")\n    return _yolo_model\n\n\nclass EasyOCRClient:'

if old in content:
    content = content.replace(old, new)
    with open(r'E:\cp_projects\manhwa\agents\agent1_extractor.py', 'w') as f:
        f.write(content)
    print('Done')
else:
    print('NOT FOUND')