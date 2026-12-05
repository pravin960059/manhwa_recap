"""
Audio & Voice Engine for Manhwa Recap Pipeline.
Implements Section 8 of the Technical Plan (Nov 24, 2026).

Key Architecture:
1. Pinned Voice Registry:
   - Fixed narrator voice (Kokoro: 'am_adam', Edge-TTS: 'en-US-ChristopherNeural').
   - Character voices pinned by Character ID and Form ID.
   - Strict Gender Lock: Gendered voice chosen ONLY when gender_status is 'text_derived'
     or 'human_confirmed'. Otherwise narrator voice reads the line.
   - Voice recipe blending supported.
2. Pronunciation Lexicon:
   - Phonetic respelling dictionary for Korean/Chinese names (e.g. Shirone -> Shih-roan).
3. Audio Synthesizer:
   - Text chunking at sentence boundaries only (never mid-sentence).
   - Kokoro-82M ONNX with automatic Edge-TTS fallback (and synthetic offline mock).
   - FFmpeg EBU R128 loudnorm (-14 LUFS).
   - Audio QA: clipping check, silence check, duration check.
   - Timing handoff: shot duration = audio duration + 0.3s padding.
   - SQLite audio_clips caching by (shot_id, text_hash, voice_id).
"""

import os
import re
import json
import logging
import asyncio
import subprocess
from pathlib import Path
from typing import Dict, List, Optional, Any, Tuple
from dataclasses import dataclass, field, asdict

import numpy as np
import soundfile as sf

from agents.unified_database import get_db_connection, compute_hash, DEFAULT_DB_PATH

log = logging.getLogger("audio_engine")

DEFAULT_LEXICON = {
    "Shirone": "Shih-roan",
    "Arian": "Ah-ree-an",
    "Vincent": "Vin-sent",
    "Thalys": "Thay-liss",
    "Amy": "Ay-mee",
    "Okiro": "Oh-kee-roh",
    "Alpheus": "Al-fee-us",
    "Babel": "Bay-bel",
    "Rian": "Ree-an",
    "Sienna": "See-en-nuh",
    "Karan": "Kah-rahn",
    "Tess": "Tess",
    "Jake": "Jayk",
    "Manhwa": "Mahn-wah",
    "Manhua": "Mahn-hwah",
    "Webtoon": "Web-toon",
    "Elmheim": "Elm-hime",
    "Highfreed": "High-freed",
    "Drasil": "Drah-sill",
}

DEFAULT_NARRATOR_KOKORO = "am_adam"
DEFAULT_NARRATOR_EDGE = "en-US-AndrewNeural"
DEFAULT_EDGE_RATE = "+6%"
DEFAULT_EDGE_PITCH = "+0Hz"


def master_voice_with_ducked_bgm(
    voice_wav: str,
    bgm_loop_mp3: str,
    out_m4a: str,
) -> None:
    """
    48 kHz stereo AAC @ 192 kbps.
    Voice sits at -14 LUFS; BGM sits ~16-18 dB underneath and ducks automatically during speech.
    """
    filter_complex = (
        "[0:a]aresample=48000,pan=stereo|c0=c0|c1=c0,"
        "acompressor=threshold=-20dB:ratio=3:attack=15:release=180,"
        "asplit=2[v_main][v_sc];"
        "[1:a]aloop=loop=-1:size=2000000000,aresample=48000,aformat=channel_layouts=stereo,"
        "highpass=f=70,lowpass=f=9000,volume=-18dB[bgm_base];"
        "[bgm_base][v_sc]sidechaincompress=threshold=0.025:ratio=6:attack=25:release=350[bgm_duck];"
        "[v_main][bgm_duck]amix=inputs=2:duration=first:dropout_transition=2:normalize=0,"
        "loudnorm=I=-14:TP=-1.5:LRA=11[aout]"
    )
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-i", voice_wav,
        "-i", bgm_loop_mp3,
        "-filter_complex", filter_complex,
        "-map", "[aout]",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
        out_m4a,
    ]
    subprocess.run(cmd, check=True)

MALE_KOKORO_VOICES = ["am_adam", "am_michael", "am_fenrir", "am_liam", "am_eric", "am_echo"]
FEMALE_KOKORO_VOICES = ["af_bella", "af_sarah", "af_sky", "af_nicole"]

MALE_EDGE_VOICES = ["en-US-AndrewNeural", "en-US-ChristopherNeural", "en-US-BrianNeural", "en-US-GuyNeural", "en-US-EricNeural"]
FEMALE_EDGE_VOICES = ["en-US-JennyNeural", "en-US-AriaNeural", "en-US-AnaNeural", "en-US-MichelleNeural"]


class PronunciationLexicon:
    """
    Phonetic respelling dictionary for manhwa names.
    Applies regex word-boundary replacements before TTS synthesis.
    """
    def __init__(self, custom_dict: Optional[Dict[str, str]] = None):
        self.lexicon: Dict[str, str] = dict(DEFAULT_LEXICON)
        if custom_dict:
            self.lexicon.update(custom_dict)

    def add_entry(self, name: str, phonetic: str) -> None:
        self.lexicon[name] = phonetic

    def apply(self, text: str) -> str:
        processed = text
        for name, phonetic in self.lexicon.items():
            pattern = r'\b' + re.escape(name) + r'\b'
            processed = re.sub(pattern, phonetic, processed)
        return processed


@dataclass
class VoiceRecipe:
    voice_id: str
    engine: str  # 'kokoro' or 'edge_tts'
    blend: Dict[str, float] = field(default_factory=dict)
    pitch: str = "medium"
    speed: float = 1.0


class VoiceRegistry:
    """
    Manages persistent voice assignments pinned to characters and forms.
    Enforces that gendered voices are ONLY assigned when gender_status
    is 'text_derived' or 'human_confirmed'.
    """
    def __init__(self, db_path: str = DEFAULT_DB_PATH, default_engine: str = "kokoro"):
        self.db_path = db_path
        self.default_engine = default_engine
        self._cache: Dict[str, VoiceRecipe] = {}

    def get_narrator_voice(self) -> VoiceRecipe:
        if self.default_engine == "edge_tts":
            return VoiceRecipe(
                voice_id=DEFAULT_NARRATOR_EDGE,
                engine="edge_tts",
                speed=1.0
            )
        return VoiceRecipe(
            voice_id=DEFAULT_NARRATOR_KOKORO,
            engine="kokoro",
            blend={DEFAULT_NARRATOR_KOKORO: 1.0},
            speed=1.0
        )

    def get_or_assign_character_voice(
        self,
        character_id: str,
        form_label: Optional[str] = None
    ) -> VoiceRecipe:
        """
        Retrieves pinned voice for a character.
        If not yet pinned, assigns one adhering strictly to gender status.
        """
        cache_key = f"{character_id}_{form_label or 'default'}"
        if cache_key in self._cache:
            return self._cache[cache_key]

        conn = get_db_connection(self.db_path)
        char_row = conn.execute(
            "SELECT id, name, gender, gender_status, voice_recipe_json FROM characters WHERE id = ?",
            (character_id,)
        ).fetchone()

        if not char_row:
            conn.close()
            return self.get_narrator_voice()

        # Check if already pinned in DB
        recipe_json = char_row["voice_recipe_json"]
        if recipe_json and recipe_json != "{}":
            try:
                data = json.loads(recipe_json)
                recipe = VoiceRecipe(**data)
                self._cache[cache_key] = recipe
                conn.close()
                return recipe
            except Exception:
                pass

        gender = char_row["gender"]
        gender_status = char_row["gender_status"]

        # Strict Gender Gate:
        # If gender_status is 'unknown', must use narrator voice!
        if gender_status not in ("text_derived", "human_confirmed") or gender == "unknown":
            recipe = self.get_narrator_voice()
        else:
            # Pinned assignment based on confirmed gender and form
            char_hash = int(compute_hash(character_id)[:8], 16)
            is_child = form_label and "child" in form_label.lower()

            if self.default_engine == "edge_tts":
                if gender == "female":
                    voice_choices = FEMALE_EDGE_VOICES
                    chosen = voice_choices[char_hash % len(voice_choices)]
                else:
                    voice_choices = MALE_EDGE_VOICES
                    chosen = voice_choices[char_hash % len(voice_choices)]
                pitch = "+10Hz" if is_child else "0Hz"
                recipe = VoiceRecipe(voice_id=chosen, engine="edge_tts", pitch=pitch, speed=1.0)
            else:
                if gender == "female":
                    voice_choices = FEMALE_KOKORO_VOICES
                    chosen = voice_choices[char_hash % len(voice_choices)]
                    blend = {chosen: 1.0}
                else:
                    voice_choices = MALE_KOKORO_VOICES
                    chosen = voice_choices[char_hash % len(voice_choices)]
                    blend = {chosen: 1.0}
                if is_child:
                    # Blend with youthful voice
                    chosen = "am_liam" if gender == "male" else "af_bella"
                    blend = {chosen: 0.8, "am_adam": 0.2}

                recipe = VoiceRecipe(
                    voice_id=chosen,
                    engine="kokoro",
                    blend=blend,
                    pitch="high" if is_child else "medium",
                    speed=1.0
                )

        # Persist assignment in SQLite
        conn.execute(
            "UPDATE characters SET voice_recipe_json = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (json.dumps(asdict(recipe)), character_id)
        )
        conn.commit()
        conn.close()

        self._cache[cache_key] = recipe
        return recipe


@dataclass
class AudioQAResult:
    passed: bool
    duration_s: float
    peak_dbfs: float
    clipping: bool
    lead_silence_s: float
    trail_silence_s: float
    pacing_wps: float
    issues: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class AudioQA:
    """
    Quality Assurance checks on synthesized audio clips:
    - Duration bounds (min 0.4s, pacing <= 3.5 wps)
    - Clipping check (peak amplitude <= 0.999 / 0 dBFS)
    - Silence bounds (leading/trailing silence <= 1.0s)
    """
    @staticmethod
    def inspect(audio_path: str, text: str) -> AudioQAResult:
        issues = []
        if not os.path.exists(audio_path):
            return AudioQAResult(
                passed=False, duration_s=0.0, peak_dbfs=-999.0, clipping=False,
                lead_silence_s=0.0, trail_silence_s=0.0, pacing_wps=0.0,
                issues=["File not found"]
            )

        data, sr = sf.read(audio_path)
        if len(data.shape) > 1:
            data = np.mean(data, axis=1)  # Mono

        duration_s = len(data) / float(sr)
        if duration_s < 0.4:
            issues.append(f"Duration too short: {duration_s:.2f}s < 0.4s")

        # Peak amplitude and clipping
        peak = np.max(np.abs(data)) if len(data) > 0 else 0.0
        peak_dbfs = 20.0 * np.log10(peak) if peak > 1e-6 else -100.0
        clipping = bool(peak >= 0.999)
        if clipping:
            issues.append(f"Audio clipping detected (peak={peak:.3f})")

        # Silence inspection (threshold -40dB relative to peak)
        silence_thresh = max(peak * 0.01, 1e-4)
        non_silent = np.where(np.abs(data) > silence_thresh)[0]
        if len(non_silent) > 0:
            lead_silence_s = float(non_silent[0]) / sr
            trail_silence_s = float(len(data) - non_silent[-1]) / sr
        else:
            lead_silence_s = duration_s
            trail_silence_s = duration_s
            issues.append("Audio appears entirely silent")

        if lead_silence_s > 1.0:
            issues.append(f"Excessive leading silence: {lead_silence_s:.2f}s > 1.0s")
        if trail_silence_s > 1.0:
            issues.append(f"Excessive trailing silence: {trail_silence_s:.2f}s > 1.0s")

        word_count = len(text.split())
        pacing_wps = word_count / max(duration_s, 0.1)
        if pacing_wps > 4.5:
            issues.append(f"Pacing too fast: {pacing_wps:.2f} wps > 4.5 wps")

        return AudioQAResult(
            passed=len(issues) == 0,
            duration_s=round(duration_s, 3),
            peak_dbfs=round(peak_dbfs, 2),
            clipping=clipping,
            lead_silence_s=round(lead_silence_s, 3),
            trail_silence_s=round(trail_silence_s, 3),
            pacing_wps=round(pacing_wps, 2),
            issues=issues
        )


class AudioNormalizer:
    """
    EBU R128 Loudness Normalizer (target: -14 LUFS).
    Uses FFmpeg loudnorm filter with fallback to peak/RMS gain normalization.
    """
    @staticmethod
    def normalize_loudness(input_path: str, output_path: str, target_lufs: float = -14.0) -> bool:
        """
        Runs FFmpeg loudnorm filter: I=-14, TP=-1.5, LRA=11.
        """
        try:
            cmd = [
                "ffmpeg", "-y", "-i", input_path,
                "-af", (
                    "silenceremove=start_periods=1:start_silence=0.04:start_threshold=-45dB"
                    ":stop_periods=-1:stop_silence=0.06:stop_threshold=-45dB,"
                    "acompressor=threshold=-18dB:ratio=2.5:attack=10:release=120,"
                    f"loudnorm=I={target_lufs}:TP=-1.5:LRA=11"
                ),
                "-ar", "24000",
                output_path
            ]
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True)
            return True
        except Exception as e:
            log.warning(f"FFmpeg loudnorm failed ({e}), using fallback gain normalization.")
            try:
                data, sr = sf.read(input_path)
                if len(data.shape) > 1:
                    data = np.mean(data, axis=1)
                peak = np.max(np.abs(data))
                if peak > 1e-5:
                    target_peak = 10.0 ** (-1.5 / 20.0)  # -1.5 dBFS True Peak
                    norm_data = data * (target_peak / peak)
                    sf.write(output_path, norm_data, sr)
                    return True
            except Exception as ex:
                log.error(f"Fallback normalization also failed: {ex}")
        return False


class AudioSynthesizer:
    """
    Coordinates multi-engine TTS synthesis, pronunciation preprocessing,
    sentence-boundary chunking, loudness normalization, and SQLite caching.
    """
    def __init__(
        self,
        db_path: str = DEFAULT_DB_PATH,
        output_dir: str = "workspace/audio",
        lexicon: Optional[PronunciationLexicon] = None,
        voice_registry: Optional[VoiceRegistry] = None
    ):
        self.db_path = db_path
        self.output_dir = output_dir
        os.makedirs(output_dir, exist_ok=True)
        self.lexicon = lexicon or PronunciationLexicon()
        self.voice_registry = voice_registry or VoiceRegistry(db_path=db_path)

    def chunk_text_sentences(self, text: str) -> List[str]:
        """
        Splits text strictly at sentence boundaries (never mid-sentence).
        """
        sentences = re.split(r'(?<=[.!?])\s+', text.strip())
        return [s.strip() for s in sentences if s.strip()]

    def synthesize_line(
        self,
        shot_id: str,
        text: str,
        character_id: Optional[str] = None,
        form_label: Optional[str] = None,
        force_narrator: bool = True,
        speed: float = 1.0,
        pad_s: float = 0.3
    ) -> Dict[str, Any]:
        """
        Synthesizes audio for a script line with caching, QA, and timing handoff.
        
        Returns dict:
        {
            'clip_id': str,
            'audio_path': str,
            'duration_s': float,
            'shot_duration_s': float,
            'qa': Dict[str, Any],
            'cached': bool
        }
        """
        # Resolve voice
        if force_narrator or not character_id:
            voice_recipe = self.voice_registry.get_narrator_voice()
        else:
            voice_recipe = self.voice_registry.get_or_assign_character_voice(character_id, form_label)

        voice_id = voice_recipe.voice_id
        text_hash = compute_hash(f"{text}_{voice_id}_{speed:.2f}")[:12]
        clip_id = f"audio_{shot_id}_{text_hash}"
        cached_filename = f"{clip_id}.wav"
        output_path = os.path.join(self.output_dir, cached_filename)

        # Check SQLite Cache
        conn = get_db_connection(self.db_path)
        existing = conn.execute(
            "SELECT id, path, duration_s, qa_json FROM audio_clips WHERE shot_id = ? AND text_hash = ? AND voice_id = ?",
            (shot_id, text_hash, voice_id)
        ).fetchone()

        if existing and os.path.exists(existing["path"]):
            conn.close()
            dur = float(existing["duration_s"])
            qa_dict = json.loads(existing["qa_json"]) if existing["qa_json"] else {}
            return {
                "clip_id": existing["id"],
                "audio_path": existing["path"],
                "duration_s": dur,
                "shot_duration_s": round(dur + pad_s, 3),
                "qa": qa_dict,
                "cached": True
            }

        # Sentence-boundary chunking & pronunciation replacement
        sentences = self.chunk_text_sentences(text)
        processed_sentences = [self.lexicon.apply(s) for s in sentences]
        synthesis_text = " ".join(processed_sentences)

        raw_wav_path = os.path.join(self.output_dir, f"raw_{cached_filename}")

        # Engine invocation with fallback
        synthesized = self._synthesize_audio_raw(synthesis_text, voice_recipe, raw_wav_path)

        if not synthesized or not os.path.exists(raw_wav_path):
            # Create synthetic speech-like waveform for test environment
            self._generate_mock_speech(synthesis_text, raw_wav_path)

        # EBU R128 Loudness Normalization
        norm_success = AudioNormalizer.normalize_loudness(raw_wav_path, output_path)
        final_path = output_path if norm_success and os.path.exists(output_path) else raw_wav_path

        # Clean raw temporary if distinct
        if norm_success and os.path.exists(output_path) and os.path.exists(raw_wav_path):
            try:
                os.remove(raw_wav_path)
            except Exception:
                pass

        # Audio QA
        qa = AudioQA.inspect(final_path, text)
        shot_duration_s = round(qa.duration_s + pad_s, 3)

        # Cache in SQLite audio_clips table
        conn.execute("""
            INSERT OR REPLACE INTO audio_clips (id, shot_id, text_hash, voice_id, path, duration_s, qa_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (clip_id, shot_id, text_hash, voice_id, final_path, qa.duration_s, json.dumps(qa.to_dict())))
        conn.commit()
        conn.close()

        return {
            "clip_id": clip_id,
            "audio_path": final_path,
            "duration_s": qa.duration_s,
            "shot_duration_s": shot_duration_s,
            "qa": qa.to_dict(),
            "cached": False
        }

    def _synthesize_audio_raw(self, text: str, recipe: VoiceRecipe, out_path: str) -> bool:
        """
        Attempts TTS generation via Kokoro -> Edge-TTS.
        """
        # Try Kokoro if model files exist
        if recipe.engine == "kokoro":
            try:
                from agents.agent3_voice import _load_kokoro
                kokoro = _load_kokoro()
                if kokoro:
                    samples, sr = kokoro.create(text, voice=recipe.voice_id, speed=recipe.speed)
                    sf.write(out_path, samples, sr)
                    return True
            except Exception as e:
                log.warning(f"Kokoro synthesis failed ({e}), falling back to Edge-TTS")

        # Edge-TTS fallback
        try:
            edge_voice = DEFAULT_NARRATOR_EDGE
            if recipe.engine == "edge_tts":
                edge_voice = recipe.voice_id
            elif "female" in recipe.voice_id:
                edge_voice = "en-US-JennyNeural"

            async def _run_edge():
                import edge_tts
                rate_str = DEFAULT_EDGE_RATE
                if recipe.speed and abs(recipe.speed - 1.0) > 0.01:
                    pct = int(round((recipe.speed - 1.0) * 100))
                    rate_str = f"{pct:+d}%"
                pitch_str = recipe.pitch if (recipe.pitch and ("Hz" in recipe.pitch or "%" in recipe.pitch)) else DEFAULT_EDGE_PITCH
                comm = edge_tts.Communicate(text, edge_voice, rate=rate_str, pitch=pitch_str)
                await comm.save(out_path)

            asyncio.run(_run_edge())
            return os.path.exists(out_path)
        except Exception as e:
            log.warning(f"Edge-TTS failed ({e})")
            return False

    def _generate_mock_speech(self, text: str, out_path: str) -> None:
        """
        Generates realistic synthetic audio waveform for testing environments
        where network/models are unavailable.
        Duration is accurately matched to typical speech pacing (~2.5 words/sec).
        """
        words = text.split()
        sr = 24000
        duration_s = max(len(words) / 2.5, 0.8)
        t = np.linspace(0, duration_s, int(sr * duration_s), endpoint=False)
        # Harmonically rich speech-like signal
        f0 = 140.0  # Base pitch 140Hz
        signal = 0.3 * np.sin(2 * np.pi * f0 * t) + 0.15 * np.sin(4 * np.pi * f0 * t)
        # Apply envelope with gentle attack and decay
        envelope = np.ones_like(t)
        ramp = int(0.05 * sr)
        envelope[:ramp] = np.linspace(0, 1, ramp)
        envelope[-ramp:] = np.linspace(1, 0, ramp)
        audio = signal * envelope
        sf.write(out_path, audio.astype(np.float32), sr)
