import easyocr
import sys

def main():
    print("Initializing EasyOCR...")
    reader = easyocr.Reader(['en'])
    print("Reading text from page_001.jpg...")
    result = reader.readtext('workspace/scraped/page_001.jpg', detail=0)
    print("OCR Result:")
    print(" ".join(result))

if __name__ == "__main__":
    main()
