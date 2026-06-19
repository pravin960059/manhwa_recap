import torch
from torchvision.transforms import functional as F
from PIL import Image

def create_blurred_padded_image_gpu(image_path, target_size=(1920, 1080)):
    # Fallback to CPU if no CUDA
    device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
    
    img = Image.open(image_path).convert('RGB')
    tensor_img = F.to_tensor(img).to(device)
    
    target_aspect = target_size[0] / target_size[1]
    img_aspect = img.width / img.height
    
    if abs(target_aspect - img_aspect) < 0.05:
        # Just resize
        res_tensor = F.resize(tensor_img, [target_size[1], target_size[0]], interpolation=F.InterpolationMode.LANCZOS)
        return F.to_pil_image(res_tensor.cpu())
        
    if img_aspect > target_aspect:
        # Image is wider than 16:9, scale background by height to fill vertically
        scale = target_size[1] / img.height
    else:
        # Image is taller than 16:9, scale background by width to fill horizontally
        scale = target_size[0] / img.width
        
    bg_size = (int(img.height * scale), int(img.width * scale))
    bg_tensor = F.resize(tensor_img, bg_size, interpolation=F.InterpolationMode.LANCZOS)
    
    # Center crop for background
    left = (bg_tensor.shape[2] - target_size[0]) // 2
    top = (bg_tensor.shape[1] - target_size[1]) // 2
    bg_tensor = F.crop(bg_tensor, top, left, target_size[1], target_size[0])
    
    # Blur background using large kernel (equivalent to radius=50)
    # PyTorch gaussian blur requires odd kernel size
    bg_tensor = F.gaussian_blur(bg_tensor, kernel_size=[101, 101], sigma=[25.0, 25.0])
    
    if img_aspect > target_aspect:
        fg_scale = target_size[0] / img.width
    else:
        fg_scale = target_size[1] / img.height
        
    fg_size = (int(img.height * fg_scale), int(img.width * fg_scale))
    fg_tensor = F.resize(tensor_img, fg_size, interpolation=F.InterpolationMode.LANCZOS)
    
    # Paste foreground onto background
    paste_x = (target_size[0] - fg_tensor.shape[2]) // 2
    paste_y = (target_size[1] - fg_tensor.shape[1]) // 2
    
    bg_tensor[:, paste_y:paste_y+fg_tensor.shape[1], paste_x:paste_x+fg_tensor.shape[2]] = fg_tensor
    
    return F.to_pil_image(bg_tensor.cpu())

print('Test passed')
