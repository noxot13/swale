"""Kokoro v1.0 voices. Prefix letter = language, second letter = f(emale)/m(ale)."""
from __future__ import annotations

VOICES = [
    "af_alloy", "af_aoede", "af_bella", "af_heart", "af_jessica", "af_kore", "af_nicole", "af_nova",
    "af_river", "af_sarah", "af_sky", "am_adam", "am_echo", "am_eric", "am_fenrir", "am_liam",
    "am_michael", "am_onyx", "am_puck", "am_santa",
    "bf_alice", "bf_emma", "bf_isabella", "bf_lily", "bm_daniel", "bm_fable", "bm_george", "bm_lewis",
    "ef_dora", "em_alex", "em_santa",
    "ff_siwis",
    "hf_alpha", "hf_beta", "hm_omega", "hm_psi",
    "if_sara", "im_nicola",
    "jf_alpha", "jf_gongitsune", "jf_nezumi", "jf_tebukuro", "jm_kumo",
    "pf_dora", "pm_alex", "pm_santa",
    "zf_xiaobei", "zf_xiaoni", "zf_xiaoxiao", "zf_xiaoyi", "zm_yunjian", "zm_yunxi", "zm_yunxia",
    "zm_yunyang",
]
DEFAULT_VOICE = "af_heart"

LANGS = {  # voice prefix -> (espeak language code, label)
    "a": ("en-us", "American English"),
    "b": ("en-gb", "British English"),
    "e": ("es", "Spanish"),
    "f": ("fr-fr", "French"),
    "h": ("hi", "Hindi"),
    "i": ("it", "Italian"),
    "j": ("ja", "Japanese"),
    "p": ("pt-br", "Brazilian Portuguese"),
    "z": ("cmn", "Mandarin Chinese"),
}


def lang_for_voice(voice: str) -> str:
    return LANGS.get(voice[:1], LANGS["a"])[0]


def voice_label(voice: str) -> str:
    lang = LANGS.get(voice[:1], ("", "Other"))[1]
    gender = {"f": "female", "m": "male"}.get(voice[1:2], "")
    name = voice.split("_", 1)[-1].capitalize()
    return f"{name} · {lang}, {gender}" if gender else f"{name} · {lang}"
