"""Film content languages, independent of the Studio interface locale.

Azure defaults follow Microsoft's public Speech voice table. Eleven compatibility
refers specifically to eleven_multilingual_v2. Regional variants belong to voices.
"""
from film_core import film_error

# id, default region, ISO 639-2/T, English, Ukrainian, native endonym, Azure voice names
_LOCALES = (
    ("uk", "UA", "ukr", "Ukrainian", "Українська", "Українська", "Polina", "Ostap"),
    ("en", "GB", "eng", "English", "Англійська", "English", "Sonia", "Ryan"),
    ("de", "DE", "deu", "German", "Німецька", "Deutsch", "Katja", "Conrad"),
    ("fr", "FR", "fra", "French", "Французька", "Français", "Denise", "Henri"),
    ("pl", "PL", "pol", "Polish", "Польська", "Polski", "Zofia", "Marek"),
    ("bg", "BG", "bul", "Bulgarian", "Болгарська", "Български", "Kalina", "Borislav"),
    ("hr", "HR", "hrv", "Croatian", "Хорватська", "Hrvatski", "Gabrijela", "Srecko"),
    ("cs", "CZ", "ces", "Czech", "Чеська", "Čeština", "Vlasta", "Antonin"),
    ("da", "DK", "dan", "Danish", "Данська", "Dansk", "Christel", "Jeppe"),
    ("nl", "NL", "nld", "Dutch", "Нідерландська", "Nederlands", "Fenna", "Maarten"),
    ("et", "EE", "est", "Estonian", "Естонська", "Eesti", "Anu", "Kert"),
    ("fi", "FI", "fin", "Finnish", "Фінська", "Suomi", "Noora", "Harri"),
    ("el", "GR", "ell", "Greek", "Грецька", "Ελληνικά", "Athina", "Nestoras"),
    ("hu", "HU", "hun", "Hungarian", "Угорська", "Magyar", "Noemi", "Tamas"),
    ("ga", "IE", "gle", "Irish", "Ірландська", "Gaeilge", "Orla", "Colm"),
    ("it", "IT", "ita", "Italian", "Італійська", "Italiano", "Elsa", "Diego"),
    ("lv", "LV", "lav", "Latvian", "Латвійська", "Latviešu", "Everita", "Nils"),
    ("lt", "LT", "lit", "Lithuanian", "Литовська", "Lietuvių", "Ona", "Leonas"),
    ("mt", "MT", "mlt", "Maltese", "Мальтійська", "Malti", "Grace", "Joseph"),
    ("pt", "PT", "por", "Portuguese", "Португальська", "Português", "Raquel", "Duarte"),
    ("ro", "RO", "ron", "Romanian", "Румунська", "Română", "Alina", "Emil"),
    ("sk", "SK", "slk", "Slovak", "Словацька", "Slovenčina", "Viktoria", "Lukas"),
    ("sl", "SI", "slv", "Slovenian", "Словенська", "Slovenščina", "Petra", "Rok"),
    ("es", "ES", "spa", "Spanish", "Іспанська", "Español", "Elvira", "Alvaro"),
    ("sv", "SE", "swe", "Swedish", "Шведська", "Svenska", "Sofie", "Mattias"),
)
_ELEVEN_V2 = frozenset("bg cs da de el en es fi fr hr it nl pl pt ro sk sv uk".split())

LANGUAGES = {}
for code, region, iso, english, ukrainian, native, first, second in _LOCALES:
    locale = f"{code}-{region}"
    LANGUAGES[code] = {
        "id": code,
        "bcp47": locale,
        "iso639_2": iso,
        "name": {"en": english, "uk": ukrainian},
        "native": native,
        "azureVoices": [f"{locale}-{name}Neural" for name in (first, second)],
        "elevenV2": code in _ELEVEN_V2,
    }


def language(code):
    """Return a film locale for a supported ISO 639-1 ID or its canonical BCP 47 tag."""
    if isinstance(code, str):
        canonical = code.lower()
        result = LANGUAGES.get(canonical.split("-", 1)[0])
        if result and canonical in (result["id"], result["bcp47"].lower()):
            return result
    raise film_error("Select a supported film language.", "film_language", 422)
