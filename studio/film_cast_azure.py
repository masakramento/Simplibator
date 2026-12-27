"""Microsoft-published Child voices in the Studio Film language catalog, checked 2026-11-26."""
from film_languages import language as film_language

SOURCE = "https://learn.microsoft.com/en-us/azure/ai-services/speech-service/language-support?tabs=text-to-speech"
CHILD_VOICES = {
    "de": ("de-DE-GiselaNeural",),
    "en": ("en-GB-MaisieNeural", "en-US-AnaNeural"),
    "es": ("es-MX-MarinaNeural",),
    "fr": ("fr-FR-EloiseNeural",),
    "it": ("it-IT-PierinaNeural",),
    "pt": ("pt-BR-LeticiaNeural",),
}


def voices(language):
    info=film_language(language)
    return [*info["azureVoices"],*CHILD_VOICES.get(info["id"],())]


def voice_locale(language, voice):
    # A regional voice is allowed only within its Film language. The exact regional tag belongs in SSML.
    if not isinstance(voice,str) or voice not in voices(language):
        return None
    return voice.rsplit("-",1)[0]
