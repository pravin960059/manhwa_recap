"""Local hardware acceleration for Intel Core Ultra (Arc iGPU + AI Boost NPU).

This machine has NO NVIDIA GPU. Instead of falling back to slow CPU inference,
we route ONNX Runtime models (RapidOCR, Kokoro TTS) onto the Intel iGPU/NPU via
the OpenVINO Execution Provider. Every helper degrades gracefully to CPU so the
pipeline never breaks if OpenVINO is missing or a device is unavailable.

Config (config/settings.json):
    "use_openvino":        true            # master switch (default true)
    "openvino_ocr_device": "GPU"           # "GPU" (iGPU) | "NPU" | "CPU"
    "openvino_tts_device": "GPU"           # device for Kokoro TTS
"""
import os

from agents.common import get_logger, load_config

log = get_logger("hw_accel")

_OV_LIBS_LOADED = False
_OCR_PATCHED = False


def _load_openvino_libs():
    """Expose OpenVINO's bundled DLLs to ONNX Runtime (required on Windows)."""
    global _OV_LIBS_LOADED
    if _OV_LIBS_LOADED:
        return
    _OV_LIBS_LOADED = True
    try:
        import openvino
        libs_dir = os.path.join(os.path.dirname(openvino.__file__), "libs")
        if os.path.isdir(libs_dir) and hasattr(os, "add_dll_directory"):
            os.add_dll_directory(libs_dir)
    except Exception as e:
        log.debug(f"OpenVINO lib preload skipped: {e}")


def openvino_enabled():
    return bool(load_config().get("use_openvino", True))


def openvino_available():
    """True if the OpenVINO Execution Provider is usable in this environment."""
    if not openvino_enabled():
        return False
    _load_openvino_libs()
    try:
        import onnxruntime as ort
        return "OpenVINOExecutionProvider" in ort.get_available_providers()
    except Exception:
        return False


def available_devices():
    try:
        from openvino import Core
        return Core().available_devices
    except Exception:
        return []


def ov_provider(device_type="GPU"):
    """ORT provider list targeting an Intel device, with CPU fallback."""
    return [
        ("OpenVINOExecutionProvider", {"device_type": device_type}),
        ("CPUExecutionProvider", {}),
    ]


def patch_rapidocr_openvino():
    """Route rapidocr_onnxruntime's ONNX sessions onto the Intel iGPU/NPU.

    Call once BEFORE constructing RapidOCR(). Returns True if the patch was
    applied, False (no-op) if OpenVINO is unavailable or disabled.
    """
    global _OCR_PATCHED
    if _OCR_PATCHED:
        return True
    if not openvino_available():
        log.info("OpenVINO EP unavailable; RapidOCR stays on CPU")
        return False

    device = load_config().get("openvino_ocr_device", "GPU").upper()
    try:
        import onnxruntime as ort
        from rapidocr_onnxruntime.utils.infer_engine import OrtInferSession

        original_get_ep_list = OrtInferSession._get_ep_list

        def patched_get_ep_list(self):
            # RapidOCR expects these attributes to exist.
            self.use_cuda = False
            self.use_directml = False
            if "OpenVINOExecutionProvider" in ort.get_available_providers():
                return ov_provider(device)
            return original_get_ep_list(self)

        OrtInferSession._get_ep_list = patched_get_ep_list
        _OCR_PATCHED = True
        log.info(f"RapidOCR routed to OpenVINO ({device}) on the Intel iGPU/NPU")
        return True
    except Exception as e:
        log.warning(f"RapidOCR OpenVINO patch failed, staying on CPU: {e}")
        return False


def enable_kokoro_openvino():
    """Best-effort: point kokoro-onnx at the OpenVINO EP via the ONNX_PROVIDER
    env var (honored by kokoro-onnx). No-op if OpenVINO is unavailable. Must be
    called before the Kokoro model is constructed."""
    # Disabled for Kokoro due to dynamic rank support issues in OpenVINO CPU/GPU plugins
    # causing it to crash during initialization.
    return False
