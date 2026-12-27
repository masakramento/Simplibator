"""Project-scoped routes for the local video template. The only downloadable files are pinned catalog entries."""

from threading import Lock, Thread

from film_core import film_error
from film_profile_assets import ASSETS, descriptor, install, verified_location
from film_profile_runtime import hardware
from film_profiles import DEFAULT, ENCODERS, MEMORY, TRANSFORMERS, checked_select, measurements, parsed, update

LOCK = Lock()
JOBS = {}


def catalog():
    specs = []
    for key in ASSETS:
        spec = descriptor(key)
        current = verified_location(spec)
        specs.append({**spec, "installed": bool(current), "location": str(current) if current else None})
    return {
        "quantizations": list(TRANSFORMERS),
        "encoders": list(ENCODERS),
        "memory": list(MEMORY),
        "assets": specs,
    }


def preview(raw):
    host = hardware()
    profile = checked_select(raw, host)
    issues = []
    try:
        profile.preflight(host=host)
    except ValueError as exc:
        issues.append({"code": getattr(exc, "code", "film_profile"), "message": str(exc)})
    return {"effective": profile.receipt(), "estimate": profile.estimate(), "issues": issues}


def get_profiles(director, tail=""):
    from film_shot_lora import reap_abandoned

    reap_abandoned()
    if str(tail).strip("/").removeprefix("profiles/") == "shot-adapters":
        from film_shot_lora import options

        return options(director)
    if str(tail).strip("/") not in {"", "profiles"}:
        raise film_error("Unknown video profile view.", "film_profile", 404)
    store = director.stages.store
    revision, raw = store.read()
    current = parsed(raw.get("$videoProfile", DEFAULT))
    with LOCK:
        installs = {key: dict(status) for (scope, key), status in JOBS.items() if scope == director.scope}
    return {
        "revision": revision,
        "selected": current,
        **preview(current),
        "hardware": hardware(),
        "catalog": catalog(),
        "measurements": measurements(director.repo),
        "installs": installs,
    }


def begin_install(director, data):
    key = data.get("id")
    spec = descriptor(key)
    if data.get("consent") is not True or data.get("manifestSha256") != spec["manifestSha256"]:
        raise film_error("Approve the exact model, license and storage destination.", "stage_consent", 403)
    scope_key = (director.scope, key)
    with LOCK:
        current = JOBS.get(scope_key)
        if current and current["state"] == "running":
            return dict(current)
        job = {"state": "running", "bytes": 0, "total": spec["bytes"]}
        JOBS[scope_key] = job

    def progress(received, total):
        with LOCK:
            job.update(bytes=received, total=total)

    def run():
        try:
            install(key, consent=True, expected_digest=spec["manifestSha256"], progress=progress)
        except (ValueError, OSError, RuntimeError, ImportError) as exc:
            # HTTP exceptions from the CDN can contain signed URLs. Only curated errors may reach the UI.
            message = (
                str(exc)
                if getattr(exc, "code", None) in {"film_model", "stage_consent"}
                else (
                    "Download interrupted. Verify network access, disk space and model account authorization, then retry."
                )
            )
            with LOCK:
                job.update(state="failed", message=message)
        else:
            with LOCK:
                job.update(state="installed", bytes=spec["bytes"])

    Thread(target=run, name="studio-ltx-install-" + key, daemon=True).start()
    return dict(job)


def post_profiles(director, tail, payload):
    action = str(tail).strip("/").removeprefix("profiles/")
    if not isinstance(payload, dict):
        raise film_error("Use a video profile request.", "film_profile", 422)
    if action == "preview":
        return preview(payload.get("profile"))
    if action == "save":
        return update(director, payload)
    if action == "shot-adapter":
        from film_shot_lora import save

        return save(director, payload)
    if action == "install":
        return begin_install(director, payload)
    raise film_error("Unknown video profile action.", "film_profile", 404)
