"""Catalogue of Gemini TTS voices, models, languages and style presets.

Kept as plain data so the CLI can list it, validate against it, and so other
ideas in this repo can import it without pulling in CLI code.
"""

# --- models ---------------------------------------------------------------

MODELS = {
    "gemini-2.5-flash-preview-tts": "Fast and cheap. Default choice for most narration.",
    "gemini-2.5-pro-preview-tts": "Higher quality prosody, better at complex style direction.",
}

DEFAULT_MODEL = "gemini-2.5-flash-preview-tts"
DEFAULT_VOICE = "Kore"

# --- voices ---------------------------------------------------------------
# name -> short character description used by --list-voices
VOICES = {
    "Zephyr": "Bright",
    "Puck": "Upbeat",
    "Charon": "Informative",
    "Kore": "Firm",
    "Fenrir": "Excitable",
    "Leda": "Youthful",
    "Orus": "Firm",
    "Aoede": "Breezy",
    "Callirrhoe": "Easy-going",
    "Autonoe": "Bright",
    "Enceladus": "Breathy",
    "Iapetus": "Clear",
    "Umbriel": "Easy-going",
    "Algieba": "Smooth",
    "Despina": "Smooth",
    "Erinome": "Clear",
    "Algenib": "Gravelly",
    "Rasalgethi": "Informative",
    "Laomedeia": "Upbeat",
    "Achernar": "Soft",
    "Alnilam": "Firm",
    "Schedar": "Even",
    "Gacrux": "Mature",
    "Pulcherrima": "Forward",
    "Achird": "Friendly",
    "Zubenelgenubi": "Casual",
    "Vindemiatrix": "Gentle",
    "Sadachbia": "Lively",
    "Sadaltager": "Knowledgeable",
    "Sulafat": "Warm",
}

# case-insensitive lookup: "kore" -> "Kore"
_VOICE_LOOKUP = {name.lower(): name for name in VOICES}


def resolve_voice(name: str) -> str:
    """Return the canonically-cased voice name, or raise ValueError."""
    canonical = _VOICE_LOOKUP.get(name.strip().lower())
    if canonical is None:
        raise ValueError(
            f"Unknown voice {name!r}. Run with --list-voices to see the {len(VOICES)} options."
        )
    return canonical


# --- languages ------------------------------------------------------------
# The model auto-detects language; passing a code only nudges it.
LANGUAGES = {
    "ar-EG": "Arabic (Egyptian)",
    "de-DE": "German (Germany)",
    "en-US": "English (US)",
    "en-IN": "English (India)",
    "es-US": "Spanish (US)",
    "fr-FR": "French (France)",
    "hi-IN": "Hindi (India)",
    "id-ID": "Indonesian",
    "it-IT": "Italian",
    "ja-JP": "Japanese",
    "ko-KR": "Korean",
    "pt-BR": "Portuguese (Brazil)",
    "ru-RU": "Russian",
    "nl-NL": "Dutch",
    "pl-PL": "Polish",
    "th-TH": "Thai",
    "tr-TR": "Turkish",
    "vi-VN": "Vietnamese",
    "ro-RO": "Romanian",
    "uk-UA": "Ukrainian",
    "bn-BD": "Bengali",
    "mr-IN": "Marathi",
    "ta-IN": "Tamil",
    "te-IN": "Telugu",
}

# --- style presets --------------------------------------------------------
# Gemini TTS is steered with natural language, so a "style" is just a prompt
# prefix. These are starting points; --instruct overrides with your own words.
STYLE_PRESETS = {
    "neutral": "Read the following text clearly and naturally",
    "narration": "Read the following text as a warm, unhurried audiobook narrator",
    "news": "Read the following text as a professional news anchor: crisp, measured, authoritative",
    "podcast": "Read the following text in a relaxed, conversational podcast tone, as if talking to a friend",
    "excited": "Say the following with genuine excitement and high energy",
    "calm": "Say the following in a calm, soothing, slow voice, as if guiding a meditation",
    "cheerful": "Say the following in a bright, cheerful, upbeat way",
    "serious": "Say the following in a serious, grave tone",
    "whisper": "Whisper the following softly",
    "sarcastic": "Say the following dripping with sarcasm",
    "ad": "Read the following as an enthusiastic advertisement voice-over with punchy delivery",
    "tutorial": "Read the following as a patient instructor explaining a step-by-step tutorial",
    "customer-support": "Read the following as a polite, reassuring customer support agent",
    "storyteller": "Tell the following as a spooky campfire story, building suspense",
    "kids": "Read the following as a playful children's storyteller, with lots of expression",
}

DEFAULT_STYLE = "neutral"
