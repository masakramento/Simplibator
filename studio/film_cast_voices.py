"""Reviewed local Film casting choices. Age labels describe the offered sound, not an actor's identity."""
from film_cast_azure import CHILD_VOICES, SOURCE as AZURE_SOURCE
from film_languages import language as film_language
from film_voice_packs import voice_options
from stage_runners_audio import holos_status, supertonic_status

SUPER = "https://huggingface.co/Supertone/supertonic-3/blob/3cadd1ee6394adea1bd021217a0e650ede09a323/LICENSE"
HOLOS = "https://huggingface.co/datasets/Morkon/holos-voices-uk-cc0/tree/0cb7c4ede75a251b2983d5848ed6b51f128c78a1"
CONTOURS = {"bright": 1.19, "gentle": 1.12}
CAST_VERSION = 2


def labels(en, uk):
    return {"en": en, "uk": uk}


def catalog(language):
    lang = film_language(language)["id"]
    options = [{"id":"stage", "group":"stage", "name":labels("Selected Voice stage", "Обраний етап озвучення"),
                "engine":"stage", "installed":True, "rights":"Selected template and provider terms", "notice":None}]
    piper = voice_options(lang)
    supertonic = supertonic_status()
    supports_super = lang in supertonic.get("languages", ())
    if supports_super:
        for sex in ("F","M"):
            for number in range(1,6):
                speaker = f"{sex}{number}"
                name = f"Supertonic · {speaker}"
                options.append({"id":"supertonic-"+speaker, "engine":"supertonic", "speaker":speaker,
                                "group":"standard", "name":labels(name,name), "installed":supertonic["installed"],
                                "rights":"BigScience Open RAIL-M", "notice":SUPER})
    if lang == "uk":
        # The author's pinned CC0 metadata describes this specific voice as a teen, not a young child.
        ready = holos_status()["installed"]
        for speaker,en,uk,group in (
            ("child-boy-mid-warm","Holos · warm teenage boy","Holos · теплий підлітковий голос","youth"),
            ("female-mezzo-adult-bright","Holos · bright adult mezzo","Holos · світле доросле мецо","standard"),
            ("male-baritone-mature-warm","Holos · warm mature baritone","Holos · теплий зрілий баритон","standard")):
            options.append({"id":"holos-"+speaker,"engine":"holos","speaker":speaker,"group":group,
                            "name":labels(en,uk),"installed":ready,"rights":"MIT model · CC0-1.0 voice","notice":HOLOS})
    for item in piper:
        options.append({"id":"pack-"+item["id"], "engine":"piper", "speaker":item["id"], "group":"standard",
                        "name":labels(item["name"],item["name"]), "installed":item["installed"],
                        "renderer":item["engine"], "rights":item["datasetLicense"], "attribution":item.get("attribution"),
                        "notice":item.get("notice")})
    for flavor,en,uk,style in (
            ("bright","Fictional child · bright","Вигаданий дитячий голос · дзвінкий","F3"),
            ("gentle","Fictional child · gentle","Вигаданий дитячий голос · м’який","M2")):
        base = next((i for i in options if i["id"] == "supertonic-"+style), None) if supports_super else None
        if base is None:
            base = next((i for i in options if i.get("engine")=="piper" and i["installed"]),
                        next((i for i in options if i.get("engine")=="piper"), None))
        if base:
            options.append({**base,"id":"child-"+flavor,"group":"child","name":labels(en,uk),
                            "contour":flavor, "sourcePreset":base["id"], "sourceName":base["name"], "processing":"local-pitch-v1"})
    for voice in CHILD_VOICES.get(lang,()):
        locale,name=voice.rsplit("-",1)
        name=name.removesuffix("Neural")
        display=f"Azure · {name} ({locale})"
        options.append({"id":"azure-child-"+voice,"group":"cloud-child","provider":"azure-api","providerVoice":voice,
                        "engine":"stage","mode":"api","installed":None,"locale":locale,"name":labels(display,display),
                        "rights":"Azure Speech service terms","notice":AZURE_SOURCE})
    return options
