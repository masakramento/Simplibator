"""Translate native graph edits into safe, portable modifications to the Studio LTX recipe."""
from copy import deepcopy
import math
import re

from film_core import film_error
from project_core import text


def invalid(message):
    return film_error(message, "workflow_edit")


def number(lo, hi, integer=False):
    def validate(value):
        if type(value) not in ((int,) if integer else (int, float)) or not lo <= value <= hi or not math.isfinite(value):
            raise invalid(f"Use a number from {lo} to {hi} for this node setting.")
        return value
    return validate


def sampler(value):
    if value not in ("euler", "euler_ancestral", "heun", "dpmpp_2m", "dpmpp_2s_ancestral", "lcm"):
        raise invalid("Select a supported LTX sampler (Euler, Euler ancestral, Heun, DPM++ 2M / 2S ancestral, or LCM).")
    return value


def sigmas(value):
    if not isinstance(value, str) or len(value) > 255:
        raise invalid("Enter a bounded descending sigma schedule.")
    try:
        floats = [float(s) for s in value.split(",")]
    except ValueError:
        floats = []
    if not (2 <= len(floats) <= 24 and floats[-1] == 0 and floats[0] > 0 and
            all(math.isfinite(x) and 0 <= x <= 1 for x in floats) and
            all(a >= b for a, b in zip(floats, floats[1:]))):
        raise invalid("Use 2–24 descending sigma values between one and zero, ending at zero.")
    return value


TUNING = {
    "KSamplerSelect": {"sampler_name": sampler},
    "ManualSigmas": {"sigmas": sigmas},
    "LTXVDualCFGGuider": {"video_cfg": number(0, 12), "audio_cfg": number(0, 12)},
    "LTXVPreprocess": {"img_compression": number(0, 100, True)},
    "LTXVAddGuide": {"strength": number(0, 2)},
    "LTXVImgToVideoInplace": {"strength": number(0, 1)},
}
FILTERS = {
    "ImageSharpen": {"sharpen_radius": number(1, 5, True), "sigma": number(.1, 10), "alpha": number(0, 5)},
    "ImageBlur": {"blur_radius": number(1, 5, True), "sigma": number(.1, 10)},
    "ImageInvert": {},
}
EMPTY = {"settings": {}, "filters": []}


def clean_layout(raw, node_ids):
    if not isinstance(raw, dict) or len(raw) > 100 or raw.keys() - node_ids:
        raise invalid("The graph layout contains unknown nodes.")
    clean = {}
    for node_id, pos in raw.items():
        if not isinstance(pos, list) or len(pos) != 2:
            raise invalid("Invalid graph node position.")
        clean[node_id] = [round(number(-1_000_000, 1_000_000)(x), 2) for x in pos]
    return clean


def filters_from(base, graph):
    extra = graph.keys() - base.keys()
    if len(extra) > 4 or any(not re.fullmatch(r"[1-9][0-9]{0,6}", n) or n in RESERVED for n in extra):
        raise invalid("Add up to four supported image filters between the tiled decoder and CreateVideo.")
    chain = []
    upstream = graph["370"]["inputs"].get("images")
    seen = set()
    while upstream != ["374", 0]:
        if (not isinstance(upstream, list) or len(upstream) != 2 or type(upstream[0]) is not str or
                type(upstream[1]) is not int or upstream[1] != 0 or upstream[0] not in extra or upstream[0] in seen):
            raise invalid("Connect image filters in a single chain from VAEDecodeTiled to CreateVideo.")
        key = upstream[0]
        seen.add(key)
        obj = graph[key]
        fields = FILTERS.get(obj["class_type"])
        if fields is None or set(obj["inputs"]) != {"image", *fields}:
            raise invalid("Supported additional nodes are ImageSharpen, ImageBlur and ImageInvert.")
        clean = {k: validate(obj["inputs"][k]) for k, validate in fields.items()}
        chain.append({"id": key, "type": obj["class_type"], "values": clean})
        upstream = obj["inputs"]["image"]
    if seen != extra:
        raise invalid("Connect or remove every additional node before saving.")
    return list(reversed(chain))


# IDs reserved by other variants of the same recipe, including the two-guide path.
RESERVED = {"501", "502", "503", "504", "505", "506", "520", "521", "522", "523",
            "530", "531", "532", "533", "388"}
DYNAMIC = {("364", "text"), ("339", "noise_seed"), ("338", "noise_seed"), ("480", "strength_model")}


def same(value, expected):
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        return type(value) in (int, float) and value == expected
    # Python otherwise considers true, 1 and 1.0 interchangeable in a nested link.
    if isinstance(expected, list):
        return isinstance(value, list) and len(value) == len(expected) and all(same(a, b) for a, b in zip(value, expected))
    return type(value) is type(expected) and value == expected


def derive(base, graph, previous=None):
    if (not isinstance(graph, dict) or len(graph) > 100 or not base.keys() <= graph.keys() or
            any(not isinstance(node, dict) or not isinstance(node.get("class_type"), str) or
                not isinstance(node.get("inputs"), dict) or node.keys() - {"class_type", "inputs", "_meta"} for node in graph.values())):
        raise invalid("The Studio recipe needs all its core nodes.")
    # Keep variant-specific authored controls when editing a graph without that guide path.
    settings = {k: v for k, v in (previous or EMPTY)["settings"].items() if k not in base}
    filters = filters_from(base, graph)
    for key, original in base.items():
        node = graph[key]
        kind, inputs = node["class_type"], node["inputs"]
        if kind != original["class_type"] or inputs.keys() != original["inputs"].keys():
            raise invalid(f"Node {key} must retain its original type and input ports.")
        for field, old in original["inputs"].items():
            value = inputs[field]
            if same(value, old) or (key, field) in DYNAMIC or (key, field) == ("370", "images"):
                continue
            validator = TUNING.get(kind, {}).get(field)
            if (key, field) == ("373", "text"):
                validator = lambda x: text(x, 1500, multiline=True)
            if not validator:
                raise invalid(f"{kind} #{key} · {field} is bound by Studio. Change shot inputs and duration in the Director.")
            settings.setdefault(key, {})[field] = validator(value)
    return {"settings": settings, "filters": filters}


def apply(base, patch):
    if not patch:
        return base
    graph = deepcopy(base)
    for key, fields in patch["settings"].items():
        if key in graph:
            graph[key]["inputs"].update(fields)
    source = ["374", 0]
    authored_ids = {item["id"] for item in patch["filters"]}
    for item in patch["filters"]:
        key = item["id"]
        if key in graph:
            # A portable filter saved on a simpler graph may occupy a new core node's ID.
            key = next(str(n) for n in range(8000000,8000100) if str(n) not in graph and str(n) not in authored_ids)
        graph[key] = {"class_type": item["type"], "inputs": {"image": source, **item["values"]}}
        source = [key, 0]
    graph["370"]["inputs"]["images"] = source
    return graph
