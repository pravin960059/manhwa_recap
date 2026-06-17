import json
with open(r'E:\cp_projects\manhwa\workspace\projects\Infinite Mage\chapter_1\ocr_raw.json') as f:
    data = json.load(f)
total = len(data)
with_text = sum(1 for p in data if p.get('dialogue', '').strip())
with_vlm = sum(1 for p in data if p.get('visual_description', '') and p['visual_description'] != 'Failed to analyze panel')
failed_vlm = sum(1 for p in data if p.get('visual_description', '') == 'Failed to analyze panel' or not p.get('visual_description', ''))
print(f'Total panels: {total}')
print(f'With OCR text: {with_text}')
print(f'With VLM desc: {with_vlm}')
print(f'Failed VLM: {failed_vlm}')
print(f'Sample OCR texts:')
for p in data[:5]:
    text = p.get('dialogue', '')[:80]
    if text.strip():
        print(f'  Panel {p["panel_id"]}: {text}')
