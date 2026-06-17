from paddleocr import PaddleOCR
import os

panels_dir = r'E:\cp_projects\manhwa\workspace\projects\eternally-regressing-knight\chapter_0\panels'
# panels that had OCR text in EasyOCR run
test_panels = ['panel_007.png','panel_018.png','panel_025.png','panel_067.png','panel_110.png','panel_139.png','panel_012.png','panel_034.png','panel_045.png','panel_060.png']

print('[TEST] Initializing PaddleOCR...')
ocr = PaddleOCR(use_textline_orientation=True, lang='en')
print('[TEST] Ready.\n')

for p in test_panels:
    path = os.path.join(panels_dir, p)
    if not os.path.exists(path):
        print(f'  SKIP {p}: not found')
        continue
    result = ocr.predict(path)
    for r in result:
        j = r.json['res']
        texts = j.get('rec_texts', [])
        scores = j.get('rec_scores', [])
        parts = [f'[{s:.2f}] {t}' for t, s in zip(texts, scores)]
    line = ' | '.join(parts) if parts else '(no text)'
    print(f'  {p}: {line}')

print('\n[TEST] Done.')
