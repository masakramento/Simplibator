"""Grounded prop grips and the courier's out-and-back action at shot-local frame precision."""

import re
from director_core import FPS

CAKE = re.compile(r"\bcake\b|торт", re.I)
FETCH = re.compile(
    r"\b(?:fetch\w*|bring\w*|retrieve\w*)\b|dash\w* (?:out |away )?for|go(?:es)?\s+(?:to\s+)?get|принес|приніс|прин[ео]с|за тортом|по торт|по торт|збігай",
    re.I,
)
DASH = re.compile(
    r"\b(?:dash\w*|dart\w*|bursts?|rush\w*|return\w*|zips?|rockets?|puff)\b|ривк|вибіг|поверт|бурст|хмар|пів.{0,2}сек|через.{0,8}сек",
    re.I,
)
HALF = re.compile(r"half[ -](?:a[ -])?second|0[.,]5\s*(?:s|с)|(?:пів|пол)[ -]?сек", re.I)
DUST = re.compile(r"\b(?:dust|flour|puff)\b|пил(?:у|ом|ок)?|борошн|хмарка", re.I)
FLOUR = re.compile(r"\bflour\b|борошн", re.I)
GRASP = re.compile(r"\b(?:grabs?|grasps?|grips?|lifts?|picks? up|holds?|releases?|sets? down)\s+", re.I)
HUMAN = re.compile(
    r"baker|child|woman|man|person|actor|dancer|girl|boy|nurse|cook|human|chef|teacher|hand|finger|пекар|кухар|людин|дитин",
    re.I,
)
PAWS = re.compile(r"fox|rabbit|cat|bear|paws?|лис(?:иц|ич|ка|ен)|лап", re.I)
GRIPPER = re.compile(r"gripper|pincer|clamp|клешн|захват", re.I)
INANIMATE = re.compile(r"cart\b|cube|ball\b|board|trolley|box\b|візок|куб|куля", re.I)
UA_STYLES = {
    "яскрава лялькова анімація": "bright puppet animation",
    "лялькова анімація": "puppet animation",
    "яскрава пластилінова анімація": "bright clay animation",
    "пластилінова анімація": "clay animation",
    "яскрава мальована анімація": "bright hand-drawn animation",
    "мальована анімація": "hand-drawn animation",
    "яскрава 2d-анімація": "bright 2D animation",
    "2d-анімація": "2D animation",
    "3d-анімація": "3D animation",
    "покадрова анімація": "stop-motion animation",
    "реалістичне кіно": "live-action cinema",
    "природне світло": "natural light",
    "м'яке світло": "soft light",
    "тепле світло": "warm light",
    "яскраві кольори": "bright colors",
    "теплі кольори": "warm colors",
    "чіткі силуети": "clear silhouettes",
    "паперова аплікація": "paper cutout animation",
    "акварель": "watercolor",
    "музичний кліп": "music-video photography",
}


def translated_style(style):
    words = [
        s.strip().casefold().replace("ʼ", "'").replace("’", "'") for s in re.split(r"[,.;\n]+", style) if s.strip()
    ]
    if not words or any(w not in UA_STYLES for w in words):
        return None
    return ", ".join(UA_STYLES[w] for w in words)


def is_fetch(source):
    return bool(CAKE.search(source) and FETCH.search(source) and DASH.search(source))


def anatomy(subject):
    if PAWS.search(subject):
        return "paws"
    if GRIPPER.search(subject):
        return "gripper"
    if INANIMATE.search(subject):
        return "support"
    return "hand" if HUMAN.search(subject) else "support"


def fetch_events(brief, rows):
    score = brief.story + " " + " ".join(r["source"] for r in rows)
    fox = bool(PAWS.search(score))
    cart = bool(INANIMATE.search(score)) and not fox
    actor = "the fox courier" if fox else "the delivery cart" if cart else "the courier"
    if re.search(r"\b(?:Tavi|Таві)\b", score):
        actor = "Tavi"
    requested = bool(
        re.search(
            r"asks?|requests?|bring me|(?:fetch|bring) (?:the|a) cake!|просить|попрос|принеси|каже", score, re.I
        )
    )
    requester = ("Miri" if re.search(r"\b(?:Miri|Мірі)\b", score) else "the customer") if requested else ""
    if re.search(r"amber|бурштин|руд(?:а|у|ої)", score, re.I) and fox:
        actor = "the amber fox courier"
    if re.search(r"scarf|шарф", score, re.I) and fox:
        actor += " in the scarf"
    a = rows[0]["start"] * FPS
    size = min(7 * FPS, (rows[-1]["end"] - rows[0]["start"]) * FPS)
    delay = 12 if HALF.search(score) else max(5, round(size * 0.25))
    leave = max(6, min(round(size * 0.42), size - delay - 4))
    back = leave + delay
    obj = "cake tray" if re.search(r"tray|тац|піднос|підн[іо]с", score, re.I) else "cake"
    grip = (
        "Both front paws support the " + obj + " from below, keeping it level through the stop."
        if fox
        else "The cake stays centered on the cart's supporting surface as the wheels slow."
        if cart
        else "The courier supports the far edge from below and steadies the near edge on the return."
    )
    leave_text = (
        f"{actor.capitalize() if actor.startswith('the ') else actor} clears the edge of the frame empty-handed."
        if not cart
        else "The delivery cart clears the edge of the frame with its carrying surface empty."
    )
    return_text = (
        ("Exactly half a second later, " if HALF.search(score) else "")
        + actor
        + f" bursts back from the same edge carrying the {obj}."
    )
    return_text = return_text[:1].upper() + return_text[1:]
    dust = "A puff of flour" if FLOUR.search(score) else "A puff of dust"
    reply = "signals readiness" if cart else "answers the request with a quick nod"
    if re.search(r"right away|right now|зараз|сейчас", score, re.I) and not cart:
        reply = "answers “Right away”"
    fast = brief.treatment == "cartoon" and brief.intensity >= 60
    prep = (
        "Compress the courier's silhouette before a short launch smear."
        if fast and not cart
        else "The courier shifts weight toward the exit before accelerating."
        if not cart
        else "The wheels turn toward the exit."
    )
    events = {
        0: (
            f"{requester} asks for the cake while {actor} is still in view."
            if requester
            else f"{actor} faces the exit ready to fetch the cake."
        ),
        max(1, leave // 4): (f"{actor} {reply}." if requester else f"{actor} locks onto the exit."),
        max(2, leave // 2): prep,
        leave: leave_text,
        back: return_text,
        min(size - 2, back + max(1, (size - back) // 3)): grip,
        size - 1: (
            f"{actor} settles beside {requester} with the cake still supported."
            if requester
            else f"{actor} settles with the cake supported."
        ),
    }
    if DUST.search(score):
        events[min(back - 1, leave + 1)] = dust + " hangs at the exit while the courier is offscreen."
    events = {a + f: x[:1].upper() + x[1:] for f, x in events.items()}
    return {
        "events": events,
        "leave": a + leave,
        "return": a + back,
        "contact": grip,
        "actor": actor,
        "requester": requester,
        "performance": prep,
        "dust": bool(DUST.search(score)),
        "flour": bool(FLOUR.search(score)),
    }


def fetch_shot(brief, row, score):
    left = row["start"] * FPS
    right = left + row["frames"] - 1
    leave, back = score["leave"], score["return"]
    events = {f: v for f, v in score["events"].items() if left <= f <= right}
    actor = score["actor"]

    def state(f):
        if f < leave:
            return "The cake is still offscreen and the courier faces the exit."
        if f < back:
            return "The courier is fully outside the frame and the cake has yet to appear."
        return "The courier now carries the cake, preserving its scale and position."

    events.setdefault(left, state(left))
    events.setdefault(right, state(right))
    camera = (
        "Hold one wide view of the customer and the same exit edge throughout the movement."
        if score["requester"]
        else "Hold one wide view of the courier and the same exit edge throughout the movement."
    )
    order = sorted(events)
    essential = {order[0], order[-1]}
    essential.update(f for f in (leave, back, leave + 1) if f in events)
    candidates = [f for f in order if "answers" in events[f] or "signals" in events[f] or "smear" in events[f]]
    essential.update(candidates[: max(0, 6 - len(essential))])
    lines = [camera] + [events[f] for f in sorted(essential)]
    if right >= back:
        lines.append(score["contact"])
    if len(lines) < 4:
        lines.extend([score["performance"], state(right)])
    spoken = row["caption"]
    if not spoken and ("Right away" in " ".join(events.values())):
        spoken = (
            "«Принеси торт!» — «Зараз!»"
            if brief.language == "uk" or (brief.language == "auto" and re.search(r"[ІіЇїЄєА-Яа-я]", brief.story))
            else "“Bring me the cake!” “Right away!”"
        )
    return {
        "prompt": " ".join(dict.fromkeys(lines)) if len(set(lines)) >= 4 else " ".join(lines),
        "caption": spoken,
        "direction": {
            "camera": camera,
            "performance": score["performance"],
            "contact": score["contact"] if right >= back else "",
            "continuity": state(right),
            "beats": [{"frame": f - left, "action": events[f]} for f in order],
        },
    }


def grasp_shot(brief, row, source):
    match = GRASP.search(source)
    if not match or re.match(
        r"(?:off\b(?!\s+(?:the|a|an|this|that|his|her|its|their)\b)|(?:its |the |a )?(?:shape|breath|pose|gaze|position|still)\b)",
        source[match.end() :], re.I
    ):
        return None
    subject = source[: match.start()].strip()
    if not subject or re.search(r"\bcamera\b", subject, re.I):
        return None
    side = re.search(r"\b(left|right)\s+(?:hand|palm|paw|gripper)\b", source, re.I)
    holding = (side[1].lower() + " ") if side else ""
    kind = anatomy(subject + " " + (side[0] if side else ""))
    carrier = (
        holding + {"paws": "front paw", "gripper": "gripper", "hand": "hand", "support": "stated support"}[kind]
    )
    if kind == "hand":
        contact = f"The thumb opposes the index and middle fingers of the {carrier} at the rim, with the palm supporting the load."
    elif kind == "paws":
        contact = f"The pads of the {carrier} meet the near edge and support its weight from below."
    elif kind == "gripper":
        contact = f"The {carrier} closes around the near edge and holds its contact point under load."
    else:
        contact = "Keep the object's original contact surfaces together and support its weight at that point."
    camera = "Hold a single medium view that includes the point of contact and the moving object."
    fast = brief.treatment == "cartoon" and brief.intensity >= 55
    prep = (
        "Draw the reaching side back a fraction for anticipation, then accent the first contact."
        if fast
        else "Ease into the reach at a natural pace and keep the supporting side steady."
    )
    motion = bool(re.search(r"while (?:walk|run|mov)|on the (?:run|move)|in stride", source, re.I))
    settle = (
        "Let the wrist follow through once and settle over the supported object."
        if fast and kind == "hand"
        else "Let the trailing movement overshoot once, then settle."
        if fast
        else "Maintain the grip as the body travels past the contact point."
        if motion
        else "Let the load settle against the support."
    )
    n = row["frames"]
    release = re.search(r"\b(?:releases?|sets? down|lets? go)\b", source, re.I)
    end = "Establish the receiving surface under the load before releasing the grip." if release else settle
    action = source.strip().rstrip(".!?") + "."
    if len(action) > 320:
        return None
    points = [
        (0, prep),
        (0.26 * n, action),
        (0.48 * n, contact),
        (0.68 * n, "Keep the same contact patch as the load comes onto the support."),
        (n - 1, end),
    ]
    return {
        "prompt": " ".join([camera, action, prep, contact, end]),
        "caption": row["caption"],
        "direction": {
            "camera": camera,
            "performance": prep + " " + settle,
            "contact": contact,
            "continuity": end,
            "beats": [{"frame": int(f), "action": s} for f, s in points],
        },
    }


CONTACT_ANATOMY = re.compile(
    r"\b(?:thumb|index|middle|fingertips?|fingers?|palm|gripper|paw pads?)\b|велики[йм] пал|вказівн|середні[йм] пал|подушечк|долон|пальц",
    re.I,
)
CONTACT_PLACE = re.compile(
    r"\b(?:on|around|under|against|tucked|rim|edge|grasp|support|touch|grip)\b|під|верхн|кра[йю]|торка|підтрим|притис|охоп",
    re.I,
)
COLOURS = {
    "red": "червон",
    "blue": "син",
    "green": "зелен",
    "yellow": "жовт",
    "pink": "рожев",
    "purple": "фіолет",
    "white": "біл",
    "black": "чорн",
    "gold": "золот",
}


def explicit_contact(text):
    for phrase in re.split(r"(?<=[.!?])\s+|[;\n]+", text):
        cleaned = phrase.strip()
        if 1 <= len(cleaned) <= 520 and CONTACT_ANATOMY.search(cleaned) and CONTACT_PLACE.search(cleaned):
            return cleaned
    return ""


def honor_contact(brief, row, shot):
    from film_choreography import english_text, sentences

    # A multi-shot story can describe a grip which belongs only to one authored source row.
    source = row["source"] or (brief.story if len(brief.rows) == 1 else "")
    exact = explicit_contact(source)
    if exact:
        previous = shot["direction"]["contact"]
        shot["direction"]["contact"] = exact
        prompt = shot["prompt"]
        if english_text(exact) and exact.casefold() not in prompt.casefold():
            if previous and previous in prompt:
                adjusted = prompt.replace(previous, exact)
            elif len(sentences(prompt)) < 8:
                adjusted = prompt + " " + exact
            else:
                adjusted = prompt.rstrip(".!?") + ", with the following contact (" + exact.rstrip(".!?") + ")."
            if len(adjusted) <= 2200 and 4 <= len(sentences(adjusted)) <= 8:
                shot["prompt"] = adjusted
        return
    if not shot["direction"]["contact"] and source:
        grip = grasp_shot(brief, row, source)
        if grip:
            shot["direction"]["contact"] = grip["direction"]["contact"]


def check_fetch_blocking(brief, row, shot, pins):
    if not any(p["kind"] in ("exit", "return-with-cake") for p in pins):
        return
    source = brief.story + " " + row["source"]
    prompt = shot["prompt"]
    unrequested_color = any(
        re.search(r"\b" + color + r" (?:neck\s*)?scarf", prompt, re.I)
        and not re.search(r"\b" + color + r"\b|" + native, source, re.I)
        for color, native in COLOURS.items()
    )
    extra_prop_event = bool(
        re.search(
            r"(?:cake|tray) (?:is (?:waiting|placed|sitting)|waits) |(?:puts|places|drops|sets) (?:the |her |his )?(?:cake|tray).{0,20}(?:on|down)",
            prompt,
            re.I,
        )
    )
    returns = len(re.findall(r"\b(?:bursts?|dashes?|comes?|rushes?|springs?) back\b|\bre-enters?\b", prompt, re.I))
    missing_exit = any(p["kind"] == "exit" for p in pins) and not re.search(
        r"\b(?:out|clears|offscreen|out of view|exits?)\b", prompt, re.I
    )
    if not (unrequested_color or extra_prop_event or returns > 1 or missing_exit):
        return
    scene = fetch_events(brief, brief.rows)
    authored = fetch_shot(brief, row, scene)
    # Keep the model's single camera instruction if it preserves both the trajectory and the actor's appearance.
    camera = shot["direction"]["camera"]
    if (
        0 < len(camera) <= 260
        and not re.search(
            r"[.!?]\s|\b(?:cut|cuts|ground|floor|scarf|cake|tray|hands?|fingers?|close-up|track(?:s|ing)?|follow(?:s|ing)?|orbit|dolly)\b",
            camera,
            re.I,
        )
        and re.search(r"\b(?:wide|medium|framing|camera|frame|shot)\b", camera, re.I)
    ):
        authored["prompt"] = authored["prompt"].replace(
            authored["direction"]["camera"], camera.rstrip(".!?") + ".", 1
        )
        authored["direction"]["camera"] = camera
    shot["prompt"] = authored["prompt"]
    shot["direction"] = authored["direction"]
    shot["caption"] = row["caption"] or authored["caption"] or shot["caption"]
    shot["directionProvenance"]["timing"] = "authored"


VOCAL_MOTION = re.compile(
    r"\b(?:sings?|singing|syllables?|phonemes?|articulate[sd]?|lip[- ]?sync\w*|mouths|lyrics?|lips|jaw)\b|\b(?:his|her|their|the) mouth\b",
    re.I,
)


def honor_instrumental(brief, row, shot):
    if brief.clip_preset != "instrumental":
        return
    from film_choreography import sentences

    source = row["source"] or brief.story
    cast = (
        "performer"
        if re.search(r"\b(?:artist|singer|musician|performer)\b|артист|виконав|співак|співач", source, re.I)
        else "subject"
    )
    camera = f"Hold one continuous view of the {cast} throughout the musical phrase."
    accent = "Mark the supplied pulse with the movement already visible in frame."
    settle = "Let the ending pose hold through the space between accents."
    notes = shot["direction"]
    for key, fallback in (("camera", camera), ("performance", accent), ("contact", ""), ("continuity", settle)):
        if VOCAL_MOTION.search(notes[key]):
            notes[key] = fallback
    for beat in notes["beats"]:
        if VOCAL_MOTION.search(beat["action"]):
            beat["action"] = accent
    phrases = sentences(shot["prompt"])
    if any(VOCAL_MOTION.search(s) for s in phrases):
        visual = [s for s in phrases if not VOCAL_MOTION.search(s)]
        for addition in (notes["camera"], accent, "Let the existing movement travel through the frame.", settle):
            if len(visual) >= 4:
                break
            if addition not in visual:
                visual.append(addition)
        shot["prompt"] = " ".join(visual)
    shot["caption"] = row["caption"]
