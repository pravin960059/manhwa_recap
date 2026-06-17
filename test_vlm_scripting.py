import os
import base64
from openai import OpenAI
from agents.common import load_config, get_api_key

def test_vlm_multiple_images():
    config = load_config()
    api_key = get_api_key(config)
    model_name = config.get("nim_vlm_model", "meta/llama-3.2-11b-vision-instruct")
    base_url = config.get("nim_base_url", "https://integrate.api.nvidia.com/v1")
    
    print(f"Testing VLM: {model_name}")
    
    # Grab the first 3 panels from chapter 1
    panel_dir = "workspace/projects/infinite-mage/chapter_1/panels"
    if not os.path.exists(panel_dir):
        print("Panels not found.")
        return
        
    panels = sorted([os.path.join(panel_dir, f) for f in os.listdir(panel_dir) if f.endswith(".png")])[:3]
    print(f"Found {len(panels)} panels to test.")
    
    content = [
        {
            "type": "text",
            "text": "These are sequential manga/manhwa panels. Please write a concise, dramatic narrative script summarizing the action and dialogue in these panels as if for an audiobook. Be engaging but brief."
        }
    ]
    
    import io
    from PIL import Image
    for p in panels:
        img = Image.open(p).convert("RGB")
        buffered = io.BytesIO()
        img.save(buffered, format="JPEG", quality=70)
        b64 = base64.b64encode(buffered.getvalue()).decode("utf-8")
        content.append({
            "type": "image_url",
            "image_url": {"url": f"data:image/jpeg;base64,{b64}"}
        })
        
    client = OpenAI(base_url=base_url, api_key=api_key)
    try:
        response = client.chat.completions.create(
            model=model_name,
            messages=[{"role": "user", "content": content}],
            max_tokens=512,
            temperature=0.7
        )
        print("RESPONSE:\n", response.choices[0].message.content)
    except Exception as e:
        print("API Error:", e)

if __name__ == "__main__":
    test_vlm_multiple_images()
