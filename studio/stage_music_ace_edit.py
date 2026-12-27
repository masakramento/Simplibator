"""Portable, bounded settings read from a native ComfyUI ACE-Step edit."""
from copy import deepcopy
import math

from film_core import film_error


def invalid(message):
    return film_error(message, "workflow_edit", 422)


def bounded(lo, hi, *, integer=False):
    def validate(value):
        numeric = type(value) is int if integer else type(value) in (float, int)
        if not numeric or not lo <= value <= hi or not math.isfinite(value):
            raise invalid(f"Choose a setting between {lo} and {hi}.")
        return value
    return validate


def options(items):
    def validate(value):
        if not isinstance(value, str) or value not in items:
            raise invalid("Choose one of the supported ACE-Step node settings.")
        return value
    return validate


def enabled(value):
    if type(value) is not bool:
        raise invalid("Choose whether to run the local audio-code model.")
    return value


KEYS = {f"{note} {kind}" for kind in ("major","minor")
        for note in ("C","C#","Db","D","D#","Eb","E","F","F#","Gb","G","G#","Ab","A","A#","Bb","B")}
TUNING = {
    "2": {"temperature":bounded(0.1,1.5), "cfg_scale":bounded(1,4), "top_p":bounded(.1,1),
          "top_k":bounded(0,64,integer=True), "keyscale":options(KEYS), "generate_audio_codes":enabled},
    "4": {"shift":bounded(1,5)},
    "6": {"steps":bounded(4,12,integer=True), "cfg":bounded(.5,2), "sampler_name":options(("euler","heun"))},
}


def clean_settings(raw):
    if not isinstance(raw,dict) or raw.keys() - TUNING.keys():
        raise invalid("Only the approved ACE-Step music settings can be saved.")
    result = {}
    for key, fields in raw.items():
        limits = TUNING[key]
        if not isinstance(fields,dict) or fields.keys() - limits.keys():
            raise invalid("The music workflow contains a Studio-bound setting.")
        if fields:
            result[key] = {name:limits[name](value) for name,value in fields.items()}
    return result


def same(value, expected):
    if isinstance(expected, list):
        # Link indices have integer types in the native recipe.
        return (isinstance(value, list) and len(value)==len(expected) and
                all(type(actual) is type(wanted) and actual==wanted for actual,wanted in zip(value,expected)))
    if type(expected) in (float,int):
        return type(value) in (float,int) and value==expected
    return type(value) is type(expected) and value==expected


def editable_fields(base_graph, edited_graph):
    if not isinstance(edited_graph,dict) or base_graph.keys()!=edited_graph.keys():
        raise invalid("Keep the eight native ACE-Step nodes and their links.")
    settings = {}
    for key, original in base_graph.items():
        node = edited_graph[key]
        if (not isinstance(node,dict) or node.keys()-{"class_type","inputs","_meta"} or
            node.get("class_type")!=original["class_type"] or not isinstance(node.get("inputs"),dict)
            or node["inputs"].keys()!=original["inputs"].keys()):
            raise invalid("Keep the original ACE-Step node types and input ports.")
        for name, expected in original["inputs"].items():
            value = node["inputs"][name]
            if name in TUNING.get(key,{}):
                settings.setdefault(key,{})[name] = value
            elif not same(value,expected):
                raise invalid(f"Node {key} input {name} is bound to this music section by Studio.")
    return clean_settings(settings)


def apply(graph, raw):
    if not raw:
        clean_settings(raw)
        return graph
    graph = deepcopy(graph)
    for key, fields in clean_settings(raw).items():
        graph[key]["inputs"].update(fields)
    return graph
