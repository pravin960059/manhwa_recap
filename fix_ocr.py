with open(r'E:\cp_projects\manhwa\agents\agent1_extractor.py', 'r') as f:
    content = f.read()

old = '''    def ocr(self, image_path, cls=True):
        with self.lock:
            try:
                import select
                self.proc.stdin.write(json.dumps({"image_path": str(image_path)}) + "\\n")
                self.proc.stdin.flush()
                
                if os.name == 'nt':
                    resp = self.proc.stdout.readline().strip()
                else:
                    ready, _, _ = select.select([self.proc.stdout], [], [], self.timeout)
                    if not ready:
                        print(f"OCR timeout after {self.timeout}s for {image_path}")
                        return []
                    resp = self.proc.stdout.readline().strip()
                
                if not resp:
                    return []
                data = json.loads(resp)
                if data["status"] == "ok":
                    return data["result"]
                else:
                    print(f"OCR error: {data.get('error', 'Unknown')}")
                    return []
            except Exception as e:
                print(f"OCR client error: {e}")
                return []'''

new = '''    def ocr(self, image_path, cls=True):
        with self.lock:
            try:
                self.proc.stdin.write(json.dumps({"image_path": str(image_path)}) + "\\n")
                self.proc.stdin.flush()
                
                result_container = {"resp": None, "error": None}
                
                def read_response():
                    try:
                        result_container["resp"] = self.proc.stdout.readline().strip()
                    except Exception as e:
                        result_container["error"] = e
                
                read_thread = threading.Thread(target=read_response)
                read_thread.start()
                read_thread.join(timeout=self.timeout)
                
                if read_thread.is_alive():
                    print(f"OCR timeout after {self.timeout}s for {image_path}")
                    return []
                
                if result_container["error"]:
                    print(f"OCR read error: {result_container['error']}")
                    return []
                
                resp = result_container["resp"]
                if not resp:
                    return []
                data = json.loads(resp)
                if data["status"] == "ok":
                    return data["result"]
                else:
                    print(f"OCR error: {data.get('error', 'Unknown')}")
                    return []
            except Exception as e:
                print(f"OCR client error: {e}")
                return []'''

if old in content:
    content = content.replace(old, new)
    with open(r'E:\cp_projects\manhwa\agents\agent1_extractor.py', 'w') as f:
        f.write(content)
    print('Done')
else:
    print('NOT FOUND - searching for alternative')
    # Try finding partial match
    idx = content.find('def ocr(self, image_path, cls=True):')
    if idx >= 0:
        print(f'Found at index {idx}')
        print(repr(content[idx:idx+100]))