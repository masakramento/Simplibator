"""Project-scoped HTTP adapter for Film training, immutable adapters and portable training kits."""
import re

import film_training as training
from film_training_models import fault


def get_training(director, tail):
    if tail in ("", "/"):
        return training.view(director.repo)
    match = re.fullmatch(r"/jobs/([a-f0-9]{32})", tail)
    if match:
        return {"job": training.job(director.repo, match[1])}
    raise fault("Unknown Film training resource.", "training_route", 404)


def post_training(director, tail, payload):
    if not isinstance(payload, dict):
        raise fault("Provide a Film training request.")
    if tail == "/start":
        return {"job": training.start(director.repo, payload)}
    if tail == "/cancel" and payload.keys() == {"jobId"}:
        return {"job": training.cancel(director.repo, payload["jobId"])}
    if tail == "/prepare" and payload.keys() == {"model", "characterId", "revision"} and payload["model"] == "ltx25":
        from film_training_kit import prepare_kit
        return {"package": prepare_kit(director.repo, payload["characterId"], payload["revision"])}
    if tail in ("/cancel", "/prepare"):
        raise fault("Select the job or dataset revision in this Film.")
    raise fault("Unknown Film training action.", "training_route", 404)
