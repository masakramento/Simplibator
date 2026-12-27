"""Film-scoped model precision and memory policy for the local two-stage LTX 2.5 graph."""

from dataclasses import dataclass
from pathlib import Path
import json
from uuid import uuid4

import bridges
from director_core import stable_hash
from film_core import film_error
from film_profile_assets import ASSETS, UPSTREAM, root, verified_location
from film_profile_runtime import GIB, hardware
from store import Conflict

TRANSFORMERS = ("auto", "w4a8", "nvfp4", "int8", "bf16")
ENCODERS = ("auto", "gemma-w4a8", "gemma-int8", "gemma-bf16")
MEMORY = ("auto", "ram", "vram")
DEFAULT = {"quantization": "auto", "encoder": "auto", "memory": "auto"}
LOCAL = ("ltx-default", "ltx-custom")


def parsed(raw):
    if not isinstance(raw, dict) or raw.keys() != DEFAULT.keys():
        raise film_error("Choose a supported LTX precision, encoder and memory policy.", "film_profile", 422)
    for field, values in (("quantization", TRANSFORMERS), ("encoder", ENCODERS), ("memory", MEMORY)):
        if not isinstance(raw[field], str) or raw[field] not in values:
            raise film_error("This LTX profile contains an unsupported option.", "film_profile", 422)
    return dict(raw)


def selection(store):
    raw = store.read()[1].get("$videoProfile")
    return parsed(raw) if raw else dict(DEFAULT)


def auto_choice(choices):
    return next((key for key in choices if verified_location(ASSETS[key])), choices[0])


def checked_select(raw, hw):
    data = parsed(raw)
    q = data["quantization"]
    if q == "auto":
        try:
            compute = float(hw.get("computeCapability") or 0)
        except (TypeError, ValueError):
            compute = 0
        priorities = ("nvfp4", "int8", "w4a8", "bf16") if compute >= 10 else ("w4a8", "int8", "nvfp4", "bf16")
        priorities = tuple(p for p in priorities if hw.get("nativeFormats", {}).get(p) is not False)
        q = auto_choice(priorities)
    enc = data["encoder"]
    if enc == "auto":
        options = (
            ("gemma-w4a8", "gemma-int8", "gemma-bf16")
            if q == "w4a8"
            else (
                ("gemma-bf16", "gemma-int8", "gemma-w4a8")
                if q == "bf16"
                else ("gemma-int8", "gemma-w4a8", "gemma-bf16")
            )
        )
        if hw.get("nativeFormats", {}).get("w4a8") is False:
            options = tuple(x for x in options if x != "gemma-w4a8")
        enc = auto_choice(options)
    return Profile(q, enc, data["memory"])


def auxiliary_weights(*, strict=False):
    found = {}
    for role in ("video_vae", "audio_vae", "upscaler"):
        for filename in bridges.LTX_MANIFEST["roles"][role]:
            name = Path(filename)
            size, sha = UPSTREAM[filename]
            spec = {"name": name.name, "role": str(name.parent), "bytes": size, "sha256": sha}
            path = verified_location(spec, hash_file=strict)
            if path:
                found[role] = (str(path.relative_to(root() / spec["role"])), size)
                break
    return found


@dataclass(frozen=True)
class Profile:
    quantization: str
    encoder: str
    memory: str

    def files(self, *, strict=False):
        selected = {}
        for role, key in (("transformer", self.quantization), ("encoder", self.encoder)):
            spec = ASSETS[key]
            target = verified_location(spec, hash_file=strict)
            if not target:
                raise film_error(
                    f"Install or verify the selected LTX file ({key}) in the Video template.",
                    "film_profile_missing",
                    409,
                )
            selected[role] = str(target.relative_to(root() / spec["role"]))
        aux = auxiliary_weights(strict=strict)
        if len(aux) != 3:
            raise film_error(
                "Install the Studio LTX video VAE, audio VAE and spatial upscaler.", "film_profile_missing", 409
            )
        return {**selected, **{role: x[0] for role, x in aux.items()}}

    def estimate(self):
        actual = auxiliary_weights()
        aux = sum(
            actual[k][1] if k in actual else UPSTREAM[bridges.LTX_MANIFEST["roles"][k][0]][0]
            for k in ("video_vae", "audio_vae", "upscaler")
        )
        payload = ASSETS[self.quantization]["bytes"] + ASSETS[self.encoder]["bytes"] + aux
        # A conservative budget for Studio's two-stage 576x320 graph. These are planning estimates in bytes.
        allowance = max(3 * GIB, round(payload * 0.08)) + round(1.5 * GIB)
        return {
            "weightBytes": payload,
            "strictVramEstimateBytes": payload + allowance,
            "workingAllowanceBytes": allowance,
            "scope": "all selected weights plus activations, CUDA and display reserve",
        }

    def preflight(self, *, strict=False, host=None, require_files=True):
        hw = host if host is not None else hardware(force=True)
        if not hw.get("gpu"):
            raise film_error("A visible local CUDA GPU is required for this LTX template.", "film_profile_gpu", 409)
        required = {"w4a8"} if self.encoder == "gemma-w4a8" else set()
        required.add(self.quantization)
        if any(hw.get("nativeFormats", {}).get(fmt) is False for fmt in required):
            raise film_error(
                "This Comfy installation lacks the selected native quantization format. Choose another precision or update ComfyUI.",
                "film_profile_format",
                409,
            )
        if self.memory == "vram":
            estimate = self.estimate()["strictVramEstimateBytes"]
            if not hw.get("totalVram") or not hw.get("freeVram"):
                raise film_error(
                    "GPU-only mode requires measured device memory capacity.", "film_profile_capacity", 409
                )
            if min(hw["totalVram"], hw["freeVram"]) < estimate:
                raise film_error(
                    f"GPU-only requires an estimated {estimate / GIB:.1f} GiB with this pair. "
                    f"The GPU has {hw['totalVram'] / GIB:.1f} GiB total and {hw['freeVram'] / GIB:.1f} GiB free. "
                    "Choose Automatic or RAM offload.",
                    "film_profile_capacity",
                    409,
                )
        if require_files:
            return self.files(strict=strict)
        return None

    def identity(self):
        return {
            "quantization": self.quantization,
            "encoder": self.encoder,
            "memoryPolicy": self.memory,
            "transformerSha256": ASSETS[self.quantization]["sha256"],
            "encoderSha256": ASSETS[self.encoder]["sha256"],
            "modelSource": ASSETS[self.quantization]["repo"],
            "modelRevision": ASSETS[self.quantization]["revision"],
        }

    def receipt(self):
        encoder = ASSETS[self.encoder]
        return {**self.identity(), "encoderSource": encoder["repo"], "encoderRevision": encoder["revision"]}


def signature(store, video):
    if video["template"] not in LOCAL:
        return None
    p = resolved(store)
    if not p:
        return None
    weights = bridges.ltx_files()
    if (
        p.memory == "auto"
        and ASSETS[p.quantization]["name"] == weights.get("transformer")
        and ASSETS[p.encoder]["name"] == weights.get("encoder")
    ):
        return None
    return stable_hash(p.identity())


def resolved(store):
    revision, settings = store.read()
    raw = settings.get("$videoProfile")
    if not raw:
        return None
    cached = getattr(store, "_film_model_choice", None)
    if cached and cached[0] == revision:
        return cached[1]
    # Each Director gets its own StageSettings instance. Freeze automatic choices while
    # this job is running, even when another Film finishes installing a new model.
    profile = checked_select(raw, hardware())
    store._film_model_choice = (revision, profile)
    return profile


def bind_engine(engine, repo, pipeline):
    if not hasattr(engine, "with_profile") or pipeline.settings["video"]["template"] not in LOCAL:
        return engine
    profile = resolved(pipeline.store)
    if hasattr(engine, "for_project"):
        return engine.for_project(repo, profile)
    return engine.with_profile(profile) if profile else engine


def update(director, data):
    if "expectedRevision" not in data:
        raise Conflict("Reload the Film stage settings before saving the video profile.")
    choice = parsed(data.get("profile"))
    stage = director.stages
    checked_select(choice, hardware()).preflight()
    with director.repo.store.connection() as con:
        con.execute("BEGIN IMMEDIATE")
        director.repo.check_idle(con)
        revision, raw = stage.store.latest(con)
        if revision != data["expectedRevision"]:
            raise Conflict("Stage settings changed in another window. Reload the video template.")
        changed = dict(raw)
        changed["$videoProfile"] = choice
        if changed != raw:
            revision = uuid4().hex
            con.execute("INSERT INTO film_stage_revisions VALUES (?,?)", (revision, json.dumps(changed)))
    return {"revision": revision, "profile": choice}


def measurements(repo):
    results = []
    with repo.store.connection() as db:
        for row in db.execute("SELECT body FROM director_takes ORDER BY rowid DESC LIMIT 32"):
            body = json.loads(row["body"])
            profile = body.get("engine", {}).get("filmProfile")
            if not profile or not profile.get("runtime", {}).get("memory", {}).get("samples"):
                continue
            results.append(
                {"take": body["id"], "profile": profile, "seconds": body["engine"].get("elapsedSeconds")}
            )
            if len(results) >= 4:
                break
    return results
