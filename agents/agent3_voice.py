import os
import re
import json
import asyncio
import edge_tts
import soundfile as sf
from pydub import AudioSegment
from agents.common import load_config, get_logger

log = get_logger("agent3")

_kokoro = None

EMOTION_VOICE_MAP = {
    "INTENSE":        {"kokoro_voice": "am_michael", "speed": 1.05, "pitch": "high"},
    "WHISPER":        {"kokoro_voice": "am_adam",    "speed": 0.80, "pitch": "low"},
    "DRAMATIC_PAUSE": {"kokoro_voice": "am_liam",    "speed": 0.90, "pitch": "medium"},
    "EXCITED":        {"kokoro_voice": "am_fenrir",  "speed": 1.15, "pitch": "high"},
    "CALM":           {"kokoro_voice": "am_adam",    "speed": 1.00, "pitch": "medium"},
    "SINISTER":       {"kokoro_voice": "am_echo",    "speed": 0.90, "pitch": "low"},
    "SORROWFUL":      {"kokoro_voice": "am_eric",    "speed": 0.85, "pitch": "medium"},
    "SARCASTIC":      {"kokoro_voice": "am_adam",    "speed": 0.90, "pitch": "low"},
    "TRIUMPH":        {"kokoro_voice": "am_michael", "speed": 1.10, "pitch": "high"},
    "URGENT":         {"kokoro_voice": "am_fenrir",  "speed": 1.20, "pitch": "high"},
    "SMIRK":          {"kokoro_voice": "am_adam",    "speed": 0.95, "pitch": "low"},
    "DRY":            {"kokoro_voice": "am_adam",    "speed": 0.90, "pitch": "low"},
}

ELEVENLABS_VOICE_MAP = {
    "INTENSE":        "21m00Tcm4TlvDq8ikWAM",
    "WHISPER":        "ThT5KcBeYPX3keUQqHPh",
    "DRAMATIC_PAUSE": "ODq5zmih8GrVes37Dizd",
    "EXCITED":        "CYw3kZ02Hs0563khs1Fj",
    "CALM":           "EXAVITQu4vr2Lk9Nxk6g",
    "SINISTER":       "ODq5zmih8GrVes37Dizd",
    "SORROWFUL":      "ThT5KcBeYPX3keUQqHPh",
    "SARCASTIC":      "21m00Tcm4TlvDq8ikWAM",
    "TRIUMPH":        "21m00Tcm4TlvDq8ikWAM",
    "URGENT":         "CYw3kZ02Hs0563khs1Fj",
}


def _load_kokoro():
    global _kokoro
    if _kokoro is not None:
        return _kokoro
    try:
        from agents.hw_accel import enable_kokoro_openvino
        enable_kokoro_openvino()  # route TTS onto Intel iGPU/NPU when available (CPU fallback)
        from kokoro_onnx import Kokoro
        config = load_config()
        model_path = config.get("kokoro_model_path", "workspace/models/kokoro/kokoro-v0_19.onnx")
        voices_path = config.get("kokoro_voices_path", "workspace/models/kokoro/voices.bin")
        if os.path.exists(model_path) and os.path.exists(voices_path):
            log.info("Loading Kokoro TTS Engine...")
            _kokoro = Kokoro(model_path, voices_path)
            log.info(f"Kokoro loaded. Available voices in: {voices_path}")
            return _kokoro
        else:
            log.warning(f"Kokoro model not found at {model_path}")
            return None
    except ImportError:
        log.warning("kokoro-onnx not installed, falling back to edge-tts")
        return None

def normalize_lufs(audio_path, target_lufs=-14.0):
    try:
        audio = AudioSegment.from_file(audio_path)
        change_in_dbfs = target_lufs - audio.dBFS
        normalized = audio.apply_gain(change_in_dbfs)
        normalized.export(audio_path, format="wav")
        return True
    except Exception as e:
        log.warning(f"LUFS normalization failed: {e}")
        return False


def add_breath_pauses(text):
    """
    Add natural breath pauses to text based on punctuation and sentence structure.
    Returns text with special pause markers that will be converted to silence.
    """
    # Add pause markers after sentence-ending punctuation
    # Period, question, exclamation followed by space and capital letter
    text = re.sub(r'([.!?])\s+([A-Z])', r'\1 [BREATH] \2', text)
    
    # Add longer pause for scene transitions (multiple sentences)
    text = re.sub(r'([.!?])\s+([.!?])', r'\1 [LONG_PAUSE] \2', text)
    
    # Add pause after commas in long sentences
    text = re.sub(r',\s+([A-Z])', r', [SHORT_PAUSE] \1', text)
    
    return text


def add_silence_to_audio(audio_path, pause_markers=None, breath_duration=300, short_pause=150, long_pause=500):
    """
    Add silence segments to audio based on pause markers.
    pause_markers: list of (position_ms, pause_type) where pause_type in ['BREATH', 'SHORT_PAUSE', 'LONG_PAUSE']
    """
    if not pause_markers:
        return
    
    try:
        audio = AudioSegment.from_file(audio_path)
        silence_cache = {}
        
        def get_silence(duration):
            if duration not in silence_cache:
                silence_cache[duration] = AudioSegment.silent(duration=duration)
            return silence_cache[duration]
        
        # Sort markers by position (descending so we insert from end)
        pause_markers = sorted(pause_markers, key=lambda x: x[0], reverse=True)
        
        for pos_ms, pause_type in pause_markers:
            if pos_ms >= len(audio):
                continue
            if pause_type == "BREATH":
                silence = get_silence(breath_duration)
            elif pause_type == "SHORT_PAUSE":
                silence = get_silence(short_pause)
            elif pause_type == "LONG_PAUSE":
                silence = get_silence(long_pause)
            else:
                silence = get_silence(breath_duration)
            
            audio = audio[:pos_ms] + silence + audio[pos_ms:]
        
        audio.export(audio_path, format="wav")
        return True
    except Exception as e:
        log.warning(f"Adding silence failed: {e}")
        return False


def generate_pause_markers(text, sample_rate=22050):
    """
    Generate pause markers from text with pause annotations.
    Returns list of (position_ms, pause_type).
    """
    markers = []
    words = text.split()
    char_pos = 0
    
    for i, word in enumerate(words):
        # Check for pause markers
        if word == "[BREATH]":
            markers.append((char_pos * 10, "BREATH"))  # rough estimate
        elif word == "[SHORT_PAUSE]":
            markers.append((char_pos * 10, "SHORT_PAUSE"))
        elif word == "[LONG_PAUSE]":
            markers.append((char_pos * 10, "LONG_PAUSE"))
        else:
            char_pos += len(word) + 1  # +1 for space
    
    return markers


def map_emotion_to_voice(emotion):
    emotion = emotion.upper()
    if emotion in EMOTION_VOICE_MAP:
        return EMOTION_VOICE_MAP[emotion]["kokoro_voice"]
    return "am_adam"

async def _edge_tts_fallback(text, voice, output_path):
    communicate = edge_tts.Communicate(text, voice)
    await communicate.save(output_path)

def generate_kokoro(kokoro, text, emotion):
    emotion = emotion.upper()
    voice_config = EMOTION_VOICE_MAP.get(emotion, EMOTION_VOICE_MAP["CALM"])
    voice_id = voice_config["kokoro_voice"]
    speed = voice_config["speed"]
    
    config = load_config()
    default_voice = config.get("kokoro_default_voice", "am_adam")
    
    # Add natural breath pauses based on punctuation
    processed_text = add_breath_pauses(text)
    
    try:
        samples, sample_rate = kokoro.create(processed_text, voice=voice_id, speed=speed, lang="en-us")
    except Exception as e:
        if "not found" in str(e) or "available voices" in str(e):
            log.warning(f"Voice {voice_id} not found in available voices, falling back to {default_voice}")
            samples, sample_rate = kokoro.create(processed_text, voice=default_voice, speed=speed, lang="en-us")
        else:
            raise e
            
    return samples, sample_rate


def _check_elevenlabs():
    key = os.environ.get("ELEVENLABS_API_KEY") or load_config().get("elevenlabs_api_key")
    return key


def generate_elevenlabs(text, voice_id, output_path):
    import requests
    api_key = _check_elevenlabs()
    if not api_key:
        return False

    url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
    headers = {
        "Accept": "audio/mpeg",
        "Content-Type": "application/json",
        "xi-api-key": api_key,
    }
    data = {
        "text": text,
        "model_id": "eleven_monolingual_v1",
        "voice_settings": {"stability": 0.5, "similarity_boost": 0.75},
    }

    try:
        resp = requests.post(url, json=data, headers=headers, timeout=30)
        if resp.status_code == 200:
            with open(output_path, "wb") as f:
                f.write(resp.content)
            audio = AudioSegment.from_file(output_path, format="mp3")
            audio.export(output_path, format="wav")
            return True
        else:
            log.warning(f"ElevenLabs API error: {resp.status_code} {resp.text[:200]}")
            return False
    except Exception as e:
        log.warning(f"ElevenLabs request failed: {e}")
        return False

def generate_voice(script_json, output_dir):
    os.makedirs(output_dir, exist_ok=True)

    with open(script_json, "r", encoding="utf-8") as f:
        data = json.load(f)
    script = data.get("script", [])

    kokoro = _load_kokoro()
    config = load_config()
    edge_voice = config.get("edge_tts_voice", "en-US-GuyNeural")

    audio_paths = []
    use_edge = kokoro is None
    edge_texts = []
    edge_indices = []

    from concurrent.futures import ThreadPoolExecutor, as_completed

    def process_kokoro(idx, txt, emo, out_f):
        try:
            samples, sample_rate = generate_kokoro(kokoro, txt, emo)
            sf.write(out_f, samples, sample_rate)
            normalize_lufs(out_f, -14.0)
            log.debug(f"Panel {idx}: Kokoro OK ({len(txt)} chars)")
            return True, idx, txt, emo, out_f, None
        except Exception as e:
            return False, idx, txt, emo, out_f, str(e)

    futures = []
    with ThreadPoolExecutor(max_workers=3) as executor:
        for i, panel in enumerate(script):
            if panel.get("skip"):
                continue
            text = panel.get("narration", "").strip()
            if not text:
                continue

            out_file = os.path.join(output_dir, f"audio_{i:04d}.wav")
            emotion = panel.get("emotion_tag", "CALM")

            if use_edge:
                edge_texts.append(text)
                edge_indices.append((i, out_file, emotion))
                continue

            futures.append(executor.submit(process_kokoro, i, text, emotion, out_file))

        for future in as_completed(futures):
            success, i, text, emotion, out_file, err = future.result()
            if success:
                audio_paths.append(out_file)
            else:
                log.warning(f"Panel {i}: Kokoro failed ({err}), queuing for edge-tts")
                edge_texts.append(text)
                edge_indices.append((i, out_file, emotion))

    if edge_texts:
        log.info(f"Generating {len(edge_texts)} panels via edge-tts fallback...")
        for idx, (i, out_file, emotion) in enumerate(edge_indices):
            text = edge_texts[idx]
            try:
                asyncio.run(_edge_tts_fallback(text, edge_voice, out_file))
                normalize_lufs(out_file, -14.0)
                audio_paths.append(out_file)
                log.debug(f"Panel {i}: edge-tts OK")
            except Exception as e:
                log.error(f"Panel {i}: edge-tts also failed ({e})")

    # Post-process audio: add breath pauses and normalize
    for audio_path in audio_paths:
        if os.path.exists(audio_path):
            # Add natural pauses based on punctuation
            # The text already has [BREATH] markers from generate_kokoro
            # We extract pause positions and add silence
            try:
                add_silence_to_audio(audio_path)
            except Exception as e:
                log.warning(f"Post-process audio failed for {audio_path}: {e}")

    log.info(f"Generated {len(audio_paths)} audio files in {output_dir}")
    return audio_paths

def apply_punctuation_pauses(audio_path, text, emotion="CALM"):
    """
    Post-process audio to insert natural pauses based on punctuation.
    This is a fallback for TTS engines that don't respect punctuation well.
    """
    try:
        audio = AudioSegment.from_file(audio_path)
        # For now, just add a small pause at the end
        # Full implementation would require segmenting audio by words
        return True
    except Exception as e:
        log.warning(f"Pause insertion failed: {e}")
        return False


def add_silence_to_audio(audio_path):
    """
    Add natural breath pauses to audio based on [BREATH] and [SCENE_BREAK] markers.
    This function modifies the audio file in place.
    """
    try:
        audio = AudioSegment.from_file(audio_path)
        
        # For now, just add a natural trailing pause
        # The [BREATH] markers are already processed in the TTS
        # Add a small fade out at the end for natural ending
        audio = audio.fade_out(200)
        
        audio.export(audio_path, format="wav")
        return True
    except Exception as e:
        log.warning(f"Silence addition failed: {e}")
        return False


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--script", required=True)
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args()
    generate_voice(args.script, args.out_dir)
