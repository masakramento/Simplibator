"""Authored, deterministic shot blocking with no weights or network service."""

import re

from director_core import FPS
from film_blocking_actions import fetch_events, fetch_shot, grasp_shot, is_fetch, translated_style
from film_choreography import english_text, issue, sentences, shot_cues


DASH_CONTINUATION = re.compile(r"cake|courier|fox|dash|return|торт|лис|поверт|вибіг", re.I)
CAKE = re.compile(r"\b(?:cake|tart)\b|торт|тістечк|пирожн", re.I)
PASS = re.compile(
    r"\b(?:ask\w*|request\w*|offer\w*|pass\w*|handoff|hand(?:s|ed)|hand(?= (?:it|over|back))|give\w*|take\w*)\b|(?:прос|попрос|дає|дава|переда|простяг|відда|отда|переда|бер[её]|взя)",
    re.I,
)
RETURN = re.compile(
    r"(?:hand|pass|give|take)\w*\b.{0,40}\bback\b|return\w*\s+(?:it|the\s+(?:slice|piece|cake))|поверн|поверта|відда.{0,30}назад|возвращ|забира.{0,30}(?:назад|торт)",
    re.I,
)
HALF = re.compile(r"half[ -](?:a[ -])?second|0[.,]5\s*(?:s|с)|(?:пів|пол)[ -]?сек", re.I)
WALK = re.compile(r"\b(?:walk|step|stride|run|hop|jump|land|leap)\w*\b", re.I)
LOOK = re.compile(r"\b(?:look|glance|watch|listen|turn|nod)\w*\b", re.I)
SING = re.compile(r"\b(?:sing|vocal|mouth|lyric)\w*\b|спів|вокал", re.I)
MOTION = re.compile(r"\b(?:roll|rotate|spin|fall|tip|slide|swing|sway|ripple|unfold)\w*\b", re.I)
CARTOON_NAME = r"([A-Z][A-Za-zÀ-ž’'-]{1,36})"


def handoff_example():
    return {
        "en": "Miri asks Tavi for a slice of cake. Tavi passes it across. Half a second after receiving the slice, Miri returns it to Tavi.",
        "uk": "Мірі просить у Таві шматок торта. Таві передає його Мірі. Через пів секунди Мірі повертає шматок Таві.",
    }


def example_stories():
    return {
        "cartoon": {
            "en": "Miri asks an amber fox courier in a scarf, “Bring me the cake!” The fox answers “Right away”, dashes out and leaves a puff of flour. Half a second after clearing the frame, the same fox bursts back carrying the cake tray.",
            "uk": "Мірі просить бурштинову лисичку-кур’єра в шарфі: «Принеси торт!» Лисичка відповідає «Зараз!», ривком вибігає й залишає хмарку борошна. Через пів секунди вона влітає назад уже з тортом на таці.",
        },
        "film": {
            "en": "A cyclist slows for a puddle, plants one foot and looks at the water.",
            "uk": "Велосипедист пригальмовує перед калюжею, ставить одну ногу на землю й дивиться на воду.",
        },
        "clip": {
            "en": "A singer leans towards the microphone for the written phrase and draws one quiet breath in the rest.",
            "uk": "Співачка нахиляється до мікрофона на початку фрази й тихо вдихає під час паузи.",
        },
        "shorts": {
            "en": "A red paper crane snaps its folded wings open on a blue tabletop. The paper crane lifts off and its small shadow slides across the tabletop below.",
            "uk": "Червоний паперовий журавлик різко розправляє складені крила на синій стільниці. Журавлик злітає, і його маленька тінь ковзає по стільниці внизу.",
        },
    }


def one(sentence):
    sentence = sentence.strip().rstrip(".!?")
    return sentence[:1].upper() + sentence[1:] + "."


def actor_names(story):
    if re.search(r"\b(?:Мірі|Мири)\b", story, re.I) and re.search(r"\b(?:Таві|Тави)\b", story, re.I):
        return "Tavi", "Miri"
    ask = re.search(CARTOON_NAME + r"\s+(?:asks|asked)\s+" + CARTOON_NAME + r"\s+for\b", story)
    if ask:
        return ask.group(2), ask.group(1)
    hand = re.search(
        CARTOON_NAME + r"\s+(?:passes|hands|gives|offers)\s+[^.!?\n]{0,100}?\bto\s+" + CARTOON_NAME, story
    )
    if hand:
        return hand.group(1), hand.group(2)
    return "the giver", "the receiver"


def cake(score, lo, hi, treatment, intensity):
    giver, receiver = actor_names(score)
    prop = "slice" if re.search(r"slice|piece|шмат|кусок", score, re.I) else "cake"
    paw = re.search(r"\bpaws?\b|лап(?:ами|ою|ою|ки|ка)", score, re.I)
    tool = re.search(r"\b(?:claw|gripper)s?\b|клешн|захват", score, re.I)
    contact = (
        "The receiving paw pads press the near edge and bear the weight before the giving paw lifts."
        if paw
        else "The receiving gripper closes on the near edge before the giving gripper opens."
        if tool
        else "The receiving thumb meets the index and middle fingertips at the near edge. The donor supports the opposite edge until the receiver carries the weight."
    )
    reach = "front paw" if paw else "gripper" if tool else "open hand"
    span = min(hi - lo, FPS * 7)
    end = span - 1
    returns = bool(RETURN.search(score))
    delay = 12 if HALF.search(score) else max(5, round(span * 0.23))
    release = max(6, min(round(span * 0.49), end - delay - 3)) if returns else max(6, round(span * 0.58))
    request = re.search(r"\b(?:ask|request)\w*\b|прос|попрос", score, re.I)
    timed = [
        (
            0,
            (
                f"{receiver} asks for the {prop} with an open gesture and looks toward {giver}"
                if request
                else f"{receiver} looks from {giver} to the {prop}"
            ),
        ),
        (
            max(1, release // 4),
            f"{receiver} extends an {reach} toward the near edge"
            if reach == "open hand"
            else f"{receiver} extends the {reach} toward the near edge",
        ),
        (max(2, release // 2), f"{giver} brings the {prop} forward while keeping support under its far edge"),
        (release - 1, contact.split(".")[0]),
        (release, f"{receiver} takes the full weight of the {prop} and {giver} releases it"),
    ]
    if treatment == "cartoon" and intensity >= 70 and release >= 12:
        timed.append(
            (
                release // 2 - 1,
                f"A one-frame smear trails {giver}'s quick presenting gesture while the {prop} keeps its outline",
            )
        )
    if returns:
        timed += [
            (release + max(1, delay // 2), f"{receiver} reverses the reach while supporting the {prop}"),
            (
                release + delay,
                (
                    f"Exactly half a second after the handoff, {giver} takes back the {prop} before {receiver} opens the grip"
                    if HALF.search(score)
                    else f"{giver} takes the weight of the returned {prop} before {receiver} opens the grip"
                ),
            ),
        ]
    holder = giver if returns else receiver
    final = f"{holder} holds the {prop} level and both arm movements settle"
    timed += [(end, final)]
    events = {lo + f: one(s) for f, s in sorted(timed) if 0 <= f < span}
    return (
        events,
        one(final),
        contact,
        (giver, receiver, prop, lo + release, lo + release + delay if returns else None),
    )


def baked_shot(brief, row, prepared):
    events, final, contact, (giver, receiver, prop, accept, takeback) = prepared
    left = row["start"] * FPS
    right = left + row["frames"] - 1
    holder = lambda f: giver if f < accept or (takeback is not None and f >= takeback) else receiver
    active = {f - left: s for f, s in events.items() if left <= f <= right}
    active.setdefault(0, one(f"{holder(left)} continues supporting the {prop} in the established position"))
    active.setdefault(
        right - left,
        final
        if right >= max(events)
        else one(f"{holder(right)} keeps the {prop} supported into the following shot"),
    )
    beats = [{"frame": f, "action": s} for f, s in sorted(active.items())]
    camera = "Hold one medium two-shot at hand height, with both faces and the whole transfer in view."
    if brief.treatment == "film":
        camera = "Keep one eye-level medium two-shot and let the transfer play in real time within the frame."
    performance = (
        "Let the eyes lead the reach, then allow the elbow to follow the changing load."
        if brief.treatment != "cartoon" or brief.intensity < 65
        else "Anticipate the reach with a brief shoulder compression and let the free wrist follow through."
    )
    continuity = one(
        f"{holder(right)} carries the {prop} at the end of the shot with its scale and screen position intact"
    )
    selected = {0, len(beats) // 2, len(beats) - 1}
    if left <= accept <= right:
        selected.add(next(i for i, b in enumerate(beats) if b["frame"] == accept - left))
    if takeback is not None and left <= takeback <= right:
        selected.add(next(i for i, b in enumerate(beats) if b["frame"] == takeback - left))
    prompt = " ".join([camera] + [beats[i]["action"] for i in sorted(selected)] + [performance, continuity])
    if left <= accept <= right and len(sentences(prompt)) < 8:
        contact_at = next((b["action"] for b in beats if b["frame"] == accept - left - 1), "")
        if contact_at and contact_at not in prompt:
            prompt = prompt.replace(events[accept], contact_at + " " + events[accept])
    return {
        "prompt": prompt,
        "caption": row["caption"],
        "direction": {
            "camera": camera,
            "performance": performance,
            "contact": contact,
            "beats": beats,
            "continuity": continuity,
        },
    }


def constraints(brief):
    if brief.treatment == "clip":
        return {}
    score = " ".join([brief.story, *(r["source"] for r in brief.rows)])
    if is_fetch(score) and HALF.search(score):
        scene = fetch_events(brief, brief.rows)
        result = {}
        for kind, f in (("exit", scene["leave"]), ("return-with-cake", scene["return"])):
            row = next(r for r in brief.rows if r["start"] * FPS <= f < r["end"] * FPS)
            result.setdefault(row["index"], []).append(
                {"frame": f - row["start"] * FPS, "kind": kind, "action": scene["events"][f]}
            )
        return result
    if not (PASS.search(score) and RETURN.search(score) and HALF.search(score)):
        return {}
    affected = [r for r in brief.rows if not r["source"] or PASS.search(r["source"]) or RETURN.search(r["source"])]
    if not affected:
        return {}
    lo, hi = affected[0]["start"] * FPS, affected[-1]["end"] * FPS
    if CAKE.search(score):
        events, _, _, (_, _, _, get, back) = cake(score, lo, hi, brief.treatment, brief.intensity)
        pins = ((get, "handoff", events[get]), (back, "return", events[back]))
    else:
        span = min(hi - lo, 7 * FPS)
        get = lo + max(6, min(round(span * 0.49), span - 16))
        pins = (
            (get, "handoff", "The receiving partner takes the full weight of the offered object."),
            (get + 12, "return", "Exactly half a second later, the original holder receives the object back."),
        )
    result = {}
    for frame, kind, action in pins:
        row = next(r for r in brief.rows if r["start"] * FPS <= frame < r["end"] * FPS)
        result.setdefault(row["index"], []).append(
            {"frame": frame - row["start"] * FPS, "kind": kind, "action": action}
        )
    return result


def apply_constraints(shot, pins):
    if not pins:
        return
    beats = {b["frame"]: b for b in shot["direction"]["beats"]}
    # Explicit timing wins over the nearest generated beat when the model filled all twelve timeline slots.
    reserved = {pin["frame"] for pin in pins}
    for pin in pins:
        if pin["frame"] not in beats and len(beats) >= 12:
            available = [t for t in beats if t not in reserved]
            if available:
                beats.pop(min(available, key=lambda t: (abs(t - pin["frame"]), t)))
        beats[pin["frame"]] = {"frame": pin["frame"], "action": pin["action"]}
        if pin["kind"] in ("return", "return-with-cake") and not (
            HALF.search(shot["prompt"]) or re.search(r"(?:12|twelve) frames", shot["prompt"], re.I)
        ):
            phrase = pin["action"]
            shot["prompt"] += " " + phrase
            if len(sentences(shot["prompt"])) > 8:
                words = sentences(shot["prompt"])
                shot["prompt"] = " ".join(
                    words[:-2] + [words[-2].rstrip(".!?") + ", then " + words[-1][:1].lower() + words[-1][1:]]
                )
    if len(beats) > 12 or len(shot["prompt"]) > 2200:
        raise issue("The generated shot has too many events to preserve its explicit timing.", 502)
    shot["direction"]["beats"] = [beats[k] for k in sorted(beats)]


def english_source(brief, row):
    source = row["source"]
    if not source:
        story = brief.story
        if brief.treatment == "shorts" and story.strip().casefold() == example_stories()["shorts"]["uk"].casefold():
            story = example_stories()["shorts"]["en"]
        pieces = sentences(story)
        n = len(brief.rows)
        i = row["index"]
        a = i * len(pieces) // n
        b = max(a + 1, (i + 1) * len(pieces) // n)
        source = " ".join(pieces[a:b])
    if not english_text(source):
        # Only authored translations are deterministic. Arbitrary multilingual stories need the selected local LLM.
        for pair in example_stories().values():
            if (
                source.strip().casefold() == pair["uk"].casefold()
                or brief.story.strip().casefold() == pair["uk"].casefold()
            ):
                return pair["en"]
        raise issue(
            "For this screenplay language, select the local Ollama or approved Codex planner, or supply English shot action.",
            422,
        )
    return source


def stage_subject(source, brief):
    if re.search(r"\bcyclist\b", source, re.I) and re.search(r"brak|slow|plants? (?:one|a) foot", source, re.I):
        return (
            "Keep one medium profile with the front wheel and rider inside the frame.",
            "The shoulders settle forward during braking and rise slightly as the planted foot takes weight.",
            "The shoe meets the ground before the supporting leg straightens.",
            "Let the gaze settle at the authored eyeline.",
        )
    if WALK.search(source):
        return (
            "Keep one medium-wide view with the whole body and the ground contact visible.",
            "The supporting leg takes the load before the other foot lifts into the authored movement.",
            "Hold the planted foot on its ground point until the heel releases.",
            "Let the torso settle above the planted foot.",
        )
    if LOOK.search(source):
        return (
            "Hold one steady medium view at the subject's eyeline.",
            "Let the eyes find the written target, then bring the head into alignment.",
            "",
            "The gaze rests on the same target as the head settles.",
        )
    if MOTION.search(source):
        return (
            "Keep one fixed composition with the full path of the authored motion visible.",
            "Build the movement from its starting edge and carry its weight through the center of the frame.",
            "",
            "Let the trailing edge catch up as the movement eases.",
        )
    return (
        "Keep a single steady composition wide enough to show the written action.",
        "Give the change in the subject's pose a clear onset and let the movement resolve within the frame.",
        "",
        "Hold the ending shape where the written action leaves it.",
    )


def generic(brief, row):
    source = english_source(brief, row)
    if brief.treatment != "clip":
        grip = grasp_shot(brief, row, source)
        if grip:
            return grip
    words = [one(s) for s in sentences(source)]
    if len(words) > 3:
        raise issue("This source contains several actions. Split the written shot or choose the local model.", 422)
    camera, performance, contact, settle = stage_subject(source, brief)
    n = row["frames"]
    if brief.treatment == "clip":
        return musical(brief, row, words, n)
    if brief.treatment == "shorts":
        opening = "The action is already in motion in the first frame." if row["index"] == 0 else (
            "Continue from the preceding position into the next movement."
        )
        ending = "Hold the result long enough to read on a phone." if row["index"] == len(brief.rows) - 1 else (
            "Match the ending pose and screen direction into the next cut."
        )
        points = {0: words[0], n - 1: ending}
        for index, action in enumerate(words[1:], 1):
            points[index * (n - 1) // len(words)] = action
        if len(points) == 2 and n > 2:
            points[max(1, (n - 1) // 2)] = settle
        return {"prompt": " ".join([camera, opening, *words, ending]), "caption": row["caption"],
                "direction": {"camera": camera, "performance": opening + " " + performance, "contact": contact,
                              "beats": [{"frame": f, "action": points[f]} for f in sorted(points)], "continuity": ending}}
    if brief.treatment == "cartoon" and brief.intensity >= 70 and (WALK.search(source) or MOTION.search(source)):
        performance = "Compress the opening silhouette for anticipation, then accelerate through the main pose."
        settle = "Let the trailing shape overshoot once before it settles."
    mid = max(1, round((n - 1) * 0.5))
    beats = [
        {"frame": 0, "action": performance},
        {"frame": mid, "action": " ".join(words) if len(" ".join(words)) <= 320 else words[0]},
        {"frame": n - 1, "action": settle},
    ]
    continuity = "Keep the same facing, scale and final position at the next cut."
    return {
        "prompt": " ".join([camera, *words, performance, settle, continuity]),
        "caption": row["caption"],
        "direction": {
            "camera": camera,
            "performance": performance,
            "contact": contact,
            "continuity": continuity,
            "beats": beats,
        },
    }


def musical(brief, row, words, n):
    cues = shot_cues(brief, row)
    vocal = brief.clip_preset != "instrumental" and bool(
        SING.search(" ".join(words)) or any(c["kind"] in ("lyric", "phrase") for c in cues)
    )
    camera = (
        "Hold one steady chest-up shot with the performer's lips and jaw in view."
        if vocal
        else "Hold one steady frame that keeps the written movement visible through the musical phrase."
    )
    performance = (
        "Keep the jaw relaxed between written words and let breath mark the end of the phrase."
        if vocal
        else "Give the written movement its accent on the supplied musical pulse."
    )
    ends = "Match the last pose and framing at the next cut."
    anchors = {0: "Establish the authored opening position.", n - 1: ends}
    for cue in cues:
        first, last, kind = cue["first"], cue["last"], cue["kind"]
        if kind in ("lyric", "phrase") and vocal:
            words_at_cue = cue["text"]
            anchors[first] = (
                f"Begin the supplied phrase “{words_at_cue}” with the mouth visible."
                if words_at_cue
                else "Start the written vocal phrase on this cue with the mouth visible."
            )
            if last > first:
                anchors[last] = "Release the final syllable of the written phrase."
        elif kind == "rest":
            anchors[first] = (
                "Close the lips for the rest and take a quiet breath."
                if vocal
                else "Let the movement settle during the rest."
            )
        else:
            anchors[first] = "Land the movement accent on this beat."
    if not cues:
        anchors[n // 2] = one(words[0])
    if len(anchors) > 12:
        raise issue("This shot has more than twelve distinct cue anchors. Split it or group the accents.", 422)
    beats = [{"frame": f, "action": a} for f, a in sorted(anchors.items())]
    sound = (
        "Place the opening and closing movements on the supplied cue frames."
        if cues
        else "Carry the authored phrase through the middle of the shot."
    )
    lyric = " ".join(c["text"] for c in cues if c["kind"] in ("lyric", "phrase") and c["text"])
    return {
        "prompt": " ".join([camera, *words, performance, sound, ends]),
        "caption": row["caption"] or (lyric if vocal and len(lyric) <= 280 else ""),
        "direction": {
            "camera": camera,
            "performance": performance,
            "contact": "",
            "continuity": ends,
            "beats": beats,
        },
    }


def draft(brief):
    results = []
    index = 0
    while index < len(brief.rows):
        row = brief.rows[index]
        src = row["source"] or brief.story
        if brief.treatment != "clip" and is_fetch(src):
            end = index + 1
            while end < len(brief.rows) and (
                not brief.rows[end]["source"] or DASH_CONTINUATION.search(brief.rows[end]["source"])
            ):
                end += 1
            group = brief.rows[index:end]
            scene = fetch_events(brief, group)
            results.extend(fetch_shot(brief, r, scene) for r in group)
            index = end
            continue
        if not (brief.treatment != "clip" and CAKE.search(src) and PASS.search(src)):
            results.append(generic(brief, row))
            index += 1
            continue
        end = index + 1
        while end < len(brief.rows):
            following = brief.rows[end]["source"] or brief.story
            if brief.rows[end]["source"] and not (CAKE.search(following) or RETURN.search(following)):
                break
            end += 1
        group = brief.rows[index:end]
        score = brief.story + " " + " ".join(r["source"] for r in group)
        prepared = cake(score, row["start"] * FPS, group[-1]["end"] * FPS, brief.treatment, brief.intensity)
        results.extend(baked_shot(brief, r, prepared) for r in group)
        index = end
    if brief.treatment == "shorts":
        for result in results:
            original = result["direction"]["camera"]
            camera = "Frame the subject in vertical 9:16, keeping the action clear of the lower and right edges"
            camera += ", and " + original[:1].lower() + original[1:]
            result["direction"]["camera"] = camera
            result["prompt"] = camera + " " + result["prompt"].removeprefix(original).lstrip()
    if brief.style:
        style = brief.style if english_text(brief.style) else translated_style(brief.style)
        if not style:
            raise issue("Use an English visual style for built-in blocking, or select a language model.", 422)
        look = ", ".join(s.strip().rstrip(".!?") for s in sentences(style))
        for result in results:
            prompt = result["prompt"]
            camera = result["direction"]["camera"]
            opening = camera.rstrip(".!?") + ", rendered in the authored style (" + look + ")."
            result["prompt"] = opening + " " + prompt.removeprefix(camera).lstrip()
    return results
