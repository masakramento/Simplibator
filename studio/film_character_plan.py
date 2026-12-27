"""Capture plan for a character identity, facial acting and visible speech shapes."""
from film_core import film_error
from project_core import text

ANGLES = [
    ("front", "Front", "Спереду", "straight-on front view"),
    ("three-left", "Three-quarter left", "Три чверті зліва", "left three-quarter view"),
    ("three-right", "Three-quarter right", "Три чверті справа", "right three-quarter view"),
    ("left", "Left profile", "Лівий профіль", "left profile"),
    ("right", "Right profile", "Правий профіль", "right profile"),
    ("back", "Back", "Ззаду", "rear view"),
    ("rear-left", "Rear three-quarter", "Ззаду у три чверті", "left rear three-quarter view"),
    ("above", "From above", "Згори", "high-angle view looking down"),
    ("below", "From below", "Знизу", "low-angle view looking up"),
    ("level", "Eye level", "На рівні очей", "eye-level view, slightly turned"),
]
ANGLE_MAP = {v[0]: v for v in ANGLES}
FRONT = ("front", "three-left", "three-right", "left", "right", "level", "above", "below", "three-left", "front")
EMOTIONS = [
    ("joy", "Joy", "Радість", "a joyful open smile"),
    ("surprise", "Surprise", "Здивування", "surprised, raised brows and widened eyes"),
    ("sadness", "Sadness", "Смуток", "sad, lowered eyelids and downturned mouth"),
    ("anger", "Anger", "Злість", "an angry frown and drawn brows"),
    ("fear", "Fear", "Страх", "afraid, eyes wide and jaw tense"),
    ("curiosity", "Curiosity", "Цікавість", "curious, one brow raised"),
]
# Visual speech gestures; language-specific letters can share the same pose.
MOUTHS = [
    ("aa","A / А","wide open jaw, relaxed lips"), ("oh","O / О","rounded open O-shaped lips"),
    ("ou","U / У","small protruding round lips"), ("e","E / Е","mouth slightly open, lips spread"),
    ("ih","I / І / И","narrow opening, corners pulled sideways"), ("pp","P B M / П Б М","lips pressed together"),
    ("ff","F V / Ф В","upper teeth touch the lower lip"), ("th","TH","tongue between front teeth"),
    ("dd","D T / Д Т","tongue tip raised behind upper teeth"), ("kk","K G / К Ґ","jaw slightly open, tongue drawn back"),
    ("ch","CH SH / Ч Ш Ж","lips project slightly forward"), ("ss","S Z / С З","teeth close together, lips spread"),
    ("nn","N L / Н Л","tongue rests on the ridge behind upper teeth"),
    ("rr","R / Р","jaw relaxed, tongue raised"), ("rest","Rest / Пауза","lips relaxed at rest"),
]
GROUPS = [
    ("neutral","Neutral face","Нейтральне обличчя","portrait close-up, neutral expression",10),
    ("body","Full-body views","Персонаж на повний зріст","head-to-toe character turnaround, entire silhouette visible",10),
    *[("emotion-"+k,en,uk,"portrait close-up, "+pose,10) for k,en,uk,pose in EMOTIONS],
    ("emotion-custom","Named emotion","Власна емоція","portrait close-up, showing",10),
    *[("mouth-"+key,label,label,"close-up on the lower face, "+pose,10) for key,label,pose in MOUTHS],
    ("mouth-custom","Other letter or sound","Інша літера або звук","close-up of the mouth pronouncing",10),
    ("motion","Motion clips","Відеорух","single continuous clip of the same character in motion",3),
]
BY_ID = {g[0]:g for g in GROUPS}
LIGHTS = ("soft skylight","even studio light","gentle side light","warm diffuse daylight","soft window light")
BACKGROUNDS = ("simple pale background", "simple muted blue background", "simple warm grey background")

def catalogue():
    return {"groups":[{"id":k,"name":{"en":en,"uk":uk},"goal":goal} for k,en,uk,_,goal in GROUPS],
            "angles":[{"id":k,"name":{"en":en,"uk":uk}} for k,en,uk,_ in ANGLES]}

def group_values(category, detail):
    if not isinstance(category,str) or category not in BY_ID:
        raise film_error("Choose a capture group from the character sheet.","character_group")
    detail = text(detail or "", 90, multiline=True)
    if category.endswith("-custom") and not detail:
        raise film_error("Name the emotion or sound for this capture group.","character_group")
    return category, detail if category.endswith("-custom") else ""

def directions(character, category, detail, index, angle=None):
    category, detail = group_values(category, detail)
    if angle is None:
        seq = tuple(ANGLE_MAP) if category=="body" else FRONT
        angle = seq[index % len(seq)]
    if not isinstance(angle,str) or angle not in ANGLE_MAP:
        raise film_error("Choose a supported camera angle.","character_angle")
    pose = BY_ID[category][3] + (" "+detail if detail else "")
    view = ANGLE_MAP[angle][3]
    caption = f"{character['trigger']}, {character['name']}, {pose}, {view}"
    prompt = ", ".join(filter(None,[character["description"] or character["name"],pose,view,
                         LIGHTS[index % len(LIGHTS)], BACKGROUNDS[(index//2) % len(BACKGROUNDS)],
                         "one character, consistent costume and proportions, clear unobstructed silhouette"]))
    return {"category":category,"detail":detail,"angle":angle,"caption":caption, "prompt":prompt}
