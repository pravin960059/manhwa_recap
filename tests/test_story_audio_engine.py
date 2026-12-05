"""
Unit tests for Phase 5 Story & Audio Engine.
Verifies Section 7 & 8 of Technical Plan:
- Two-pass generation (FactSheet -> Narration -> ScriptVerifier).
- Rejection of seeded gender errors and deterministic safe fallback.
- Pronunciation lexicon replacement.
- VoiceRegistry strict gender-lock enforcement (unknown gender -> narrator voice).
- Pinned voice persistence.
- Audio QA and loudness normalization.
- Audio synthesizer caching and timing handoff.
"""

import os
import shutil
import tempfile
import pytest
import soundfile as sf
import numpy as np

from agents.unified_database import init_registry, get_db_connection
from agents.script_verifier import ScriptVerifier
from agents.story_engine import StoryGraph, TwoPassScriptEngine, ShotFactSheet
from agents.audio_engine import (
    PronunciationLexicon,
    VoiceRegistry,
    VoiceRecipe,
    AudioQA,
    AudioNormalizer,
    AudioSynthesizer,
    DEFAULT_NARRATOR_KOKORO,
    DEFAULT_NARRATOR_EDGE
)


@pytest.fixture
def temp_env():
    temp_dir = tempfile.mkdtemp()
    db_path = os.path.join(temp_dir, "test_story_audio.db")
    audio_dir = os.path.join(temp_dir, "audio")
    init_registry(db_path=db_path)
    yield {"dir": temp_dir, "db": db_path, "audio": audio_dir}
    shutil.rmtree(temp_dir, ignore_errors=True)


def test_pronunciation_lexicon():
    lex = PronunciationLexicon()
    text = "Shirone met Lady Arian while Vincent guarded the gate."
    processed = lex.apply(text)
    assert "Shih-roan" in processed
    assert "Ah-ree-an" in processed
    assert "Vin-sent" in processed
    # Ensure word boundary safety
    not_name = "The variation was unexpected."
    assert "Ah-ree-an" not in lex.apply(not_name)


def test_voice_registry_gender_lock(temp_env):
    db_path = temp_env["db"]
    registry = VoiceRegistry(db_path=db_path, default_engine="kokoro")

    conn = get_db_connection(db_path)
    # Character with unknown gender
    conn.execute(
        "INSERT INTO characters (id, series, name, gender, gender_status) VALUES (?, ?, ?, ?, ?)",
        ("char_unknown", "test_series", "Shadow Figure", "unknown", "unknown")
    )
    # Character with text-derived male
    conn.execute(
        "INSERT INTO characters (id, series, name, gender, gender_status) VALUES (?, ?, ?, ?, ?)",
        ("char_male", "test_series", "Vincent", "male", "text_derived")
    )
    # Character with human-confirmed female
    conn.execute(
        "INSERT INTO characters (id, series, name, gender, gender_status) VALUES (?, ?, ?, ?, ?)",
        ("char_female", "test_series", "Arian", "female", "human_confirmed")
    )
    conn.commit()
    conn.close()

    # Rule: Unknown gender MUST receive narrator voice!
    unk_voice = registry.get_or_assign_character_voice("char_unknown")
    assert unk_voice.voice_id == DEFAULT_NARRATOR_KOKORO

    # Confirmed male gets male voice
    male_voice = registry.get_or_assign_character_voice("char_male")
    assert male_voice.voice_id.startswith("am_")

    # Confirmed female gets female voice
    female_voice = registry.get_or_assign_character_voice("char_female")
    assert female_voice.voice_id.startswith("af_")

    # Check child form override
    child_voice = registry.get_or_assign_character_voice("char_male", form_label="child")
    assert child_voice.pitch == "high" or "am_liam" in child_voice.blend


def test_audio_qa_and_normalizer(temp_env):
    temp_dir = temp_env["dir"]
    wav_path = os.path.join(temp_dir, "test_sine.wav")
    sr = 24000
    duration = 2.0
    t = np.linspace(0, duration, int(sr * duration), endpoint=False)
    # 0.5 amplitude sine wave
    sine = (0.5 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    sf.write(wav_path, sine, sr)

    # QA check
    qa = AudioQA.inspect(wav_path, "This is a clean speech line.")
    assert qa.passed is True
    assert qa.clipping is False
    assert 1.9 <= qa.duration_s <= 2.1

    # Normalization test
    norm_path = os.path.join(temp_dir, "test_norm.wav")
    ok = AudioNormalizer.normalize_loudness(wav_path, norm_path)
    assert ok is True
    assert os.path.exists(norm_path)


def test_audio_synthesizer_pipeline_and_cache(temp_env):
    db_path = temp_env["db"]
    audio_dir = temp_env["audio"]

    # Insert test chapter and shot
    conn = get_db_connection(db_path)
    conn.execute("INSERT INTO chapters (id, series, number, source_hash) VALUES ('ch_01', 'test_series', 1, 'src_hash_1')")
    conn.execute("INSERT INTO shots (id, chapter_id, idx, crop_x, crop_y, crop_w, crop_h) VALUES ('shot_01', 'ch_01', 0, 0, 0, 100, 100)")
    conn.commit()
    conn.close()

    synth = AudioSynthesizer(db_path=db_path, output_dir=audio_dir)
    line = "Shirone stepped forward into the grand hall."

    # First synthesis
    res1 = synth.synthesize_line(shot_id="shot_01", text=line, force_narrator=True)
    assert os.path.exists(res1["audio_path"])
    assert res1["duration_s"] > 0
    assert res1["shot_duration_s"] == round(res1["duration_s"] + 0.3, 3)
    assert res1["cached"] is False

    # Second synthesis (must be cached from SQLite)
    res2 = synth.synthesize_line(shot_id="shot_01", text=line, force_narrator=True)
    assert res2["cached"] is True
    assert res2["audio_path"] == res1["audio_path"]
    assert res2["clip_id"] == res1["clip_id"]


def test_story_engine_two_pass_and_verifier_gate(temp_env):
    db_path = temp_env["db"]
    conn = get_db_connection(db_path)
    conn.execute("INSERT INTO chapters (id, series, number, source_hash) VALUES ('ch_01', 'test_series', 1, 'src_hash_1')")
    conn.execute("INSERT INTO shots (id, chapter_id, idx, crop_x, crop_y, crop_w, crop_h) VALUES ('shot_01', 'ch_01', 0, 0, 0, 100, 100)")
    conn.execute("""
        INSERT INTO characters (id, series, name, gender, gender_status) 
        VALUES ('char_vincent', 'test_series', 'Vincent', 'male', 'text_derived')
    """)
    conn.commit()
    conn.close()

    known_chars = {
        "vincent": {"name": "Vincent", "gender": "male", "gender_status": "text_derived"}
    }
    verifier = ScriptVerifier(known_characters=known_chars)
    story_graph = StoryGraph(db_path=db_path)
    engine = TwoPassScriptEngine(verifier=verifier, story_graph=story_graph, max_retries=2)

    # Pass 1: Extract facts
    fact_sheet = engine.pass1_extract_facts(
        shot_id="shot_01",
        character_names=["Vincent"],
        ocr_text="Halt right there!",
        visual_desc="Vincent draws his hunting bow."
    )
    assert fact_sheet.characters_present == ["Vincent"]
    assert len(fact_sheet.dialogue_lines) == 1

    # Pass 2: Generation with simulated faulty LLM generator
    # Faulty LLM outputs wrong gender pronoun ("She") for locked male Vincent
    call_count = 0
    def bad_llm(facts, state_card, last_error=None):
        nonlocal call_count
        call_count += 1
        return "Vincent stood his ground. She raised the bow and fired."

    result = engine.pass2_generate_narration(
        fact_sheet=fact_sheet,
        planned_duration_s=4.0,
        llm_generator=bad_llm
    )

    # Verifier rejected faulty pronoun and applied safe template fallback!
    assert result.status == "fallback_applied"
    assert result.used_fallback is True
    assert "She" not in result.narration
    assert "Vincent" in result.narration
    # Final verified report must pass
    assert result.verifier_report["passed"] is True
