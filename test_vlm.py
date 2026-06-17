import os
os.environ["NIM_API_KEY"] = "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"

from openai import OpenAI
import base64
from PIL import Image
from io import BytesIO

# Test with a real image
img = Image.open(r"E:\cp_projects\manhwa\workspace\projects\Infinite Mage\chapter_1\panels\panel_0001.png").convert("RGB")
buffered = BytesIO()
img.save(buffered, format="JPEG", quality=85)
base64_image = base64.b64encode(buffered.getvalue()).decode("utf-8")

client = OpenAI(base_url="https://integrate.api.nvidia.com/v1", api_key=os.environ["NIM_API_KEY"])

try:
    response = client.chat.completions.create(
        model="meta/llama-3.2-11b-vision-instruct",
        messages=[{
            "role": "user",
            "content": [
                {"type": "text", "text": "Describe this image in one sentence."},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{base64_image}"}}
            ]
        }],
        max_tokens=256,
        timeout=30.0
    )
    print(f"Response: {response.choices[0].message.content}")
except Exception as e:
    print(f"Error: {type(e).__name__}: {e}")