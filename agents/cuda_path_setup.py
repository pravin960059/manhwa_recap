"""Shared CUDA DLL path injection for Windows GPU agents."""
import os
import sys


def inject_cuda_dlls():
    """Add NVIDIA CUDA/CuDNN/NVRTC bin dirs to PATH and DLL dirs.

    Lazily call this from each GPU-dependent agent *before* importing
    the GPU library (e.g. faster-whisper, easyocr). Safe to call multiple
    times - idempotent via set-dedup.
    """
    if sys.platform != "win32":
        return

    # Disable path injection as modern python wheels natively manage their own DLL paths.
    # Manual injection can cause mismatch crashes if multiple package versions exist.
    return

    _added = set()
    paths = []
    try:
        import site
        paths = list(site.getsitepackages())
        try:
            paths.append(site.getusersitepackages())
        except AttributeError:
            pass
    except (AttributeError, Exception):
        return

    subdirs = ("nvidia/cublas/bin", "nvidia/cudnn/bin", "nvidia/cuda_nvrtc/bin")
    for base in paths:
        for sub in subdirs:
            bin_dir = os.path.join(base, sub)
            if os.path.isdir(bin_dir) and bin_dir not in _added:
                _added.add(bin_dir)
                os.environ["PATH"] = bin_dir + os.path.pathsep + os.environ.get("PATH", "")
                try:
                    os.add_dll_directory(bin_dir)
                except (AttributeError, OSError):
                    pass
