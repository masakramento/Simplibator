"""Take-specific human quality review, separate from media and boundary checks."""
from film_core import film_error

REASONS = {"identity", "motion", "composition", "script", "other"}


def settings(state):
    value = state.get("review", {})
    return {"enabled": value.get("enabled", False), "revision": value.get("revision"),
            "aiAvailable": False, "aiReason": "No qualified local visual review adapter."}


def quality(take, signature, records):
    if not take:
        return {"state": "missing", "record": None}
    record = records.get(take["id"])
    if (not record or record["signature"] != signature or take["signature"] != signature
            or record.get("sha256") != take["sha256"]):
        return {"state": "pending", "record": None}
    return {"state": record["verdict"], "record": record}


def verdict(payload):
    choice = payload.get("verdict")
    reasons = payload.get("reasons", [])
    note = payload.get("note", "")
    if choice not in {"approved", "rejected"}:
        raise film_error("Choose approved or rejected.", "director_review")
    if not isinstance(reasons, list) or len(reasons) > len(REASONS) or any(
            not isinstance(reason, str) or reason not in REASONS for reason in reasons):
        raise film_error("Choose valid review reasons.", "director_review")
    if not isinstance(note, str) or len(note) > 2000:
        raise film_error("Review notes must be at most 2000 characters.", "director_review")
    return {"verdict": choice, "reasons": list(dict.fromkeys(reasons)), "note": note.strip(), "source": "manual"}


def require_approved(rows, state):
    if settings(state)["enabled"] and any(row["quality"]["state"] != "approved" for row in rows):
        raise film_error("Review and approve every selected take before final assembly.", "director_review_required", 409)
