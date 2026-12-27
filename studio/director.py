"""Local use cases and single-lane scheduling for timed Film Director projects."""
from contextlib import AbstractContextManager
from datetime import datetime, timezone
from pathlib import Path
import traceback
from threading import RLock, Thread
from typing import Protocol
from uuid import uuid4

from director_core import LocalFrame, Plan, equal_spans, required_text, shot_status, stable_hash, timed_script
from film_core import film_error, identifier, integer
from director_review import quality, require_approved, settings as review_settings, verdict


class DirectorRepository(Protocol):
    def snapshot(self): ...
    def save_plan(self, plan, expected): ...
    def create_job(self, run, expected, take_ids=None): ...
    def alter_job(self, id, fields, *, preserve_stop=True): ...
    def select_take(self, shot_id, take_id, expected_revision, expected_take): ...
    def accept(self, shot, pair, expected_revision): ...
    def update_review(self, expected, review_revision, *, enabled=None, record=None): ...
    def review_history(self, take_id): ...
    def takes(self, shot_id): ...
    def take(self, take_id): ...
    def digest(self, path): ...
    def verified(self, sha, url): ...
    def pin(self, ref, mime, limit, check_hash=False): ...
    def staging(self) -> AbstractContextManager[Path]: ...
    def publish_take(self, directory, take, revision): ...
    def publish_export(self, directory, receipt): ...
    def publish_frame(self, directory, value, name): ...
    def graph_revision(self, revision): ...


class DirectorEngine(Protocol):
    def available(self): ...
    def render(self, work, take_id, shot, style, first, last): ...


class DirectorTimeline(Protocol):
    def inspect_take(self, path, expected, work): ...
    def frame(self, path, index, image): ...
    def difference(self, a, b, work): ...
    def render(self, cut, paths, work, output): ...


READY = {"ready", "accepted"}
ACTIVE = {"running", "stopping"}


def revision(payload, key="expectedRevision", optional=False):
    if key not in payload:
        raise film_error("Reload before updating this plan.", "director_revision")
    value = payload[key]
    return None if optional and value is None else identifier(value, "Invalid revision.")



class DirectorLane:
    """One worker across all project requests; durable checkpoints are project-local."""
    def __init__(self):
        self.lock = RLock()
        self.active = None

    def start(self, scope, job, repository, task, expected, take_ids):
        with self.lock:
            if self.active:
                raise film_error("Another Director job is in progress.", "director_busy", 409)
            repository.create_job(job, expected, take_ids)
            token = (scope, job["id"])
            self.active = token

            def work():
                try:
                    task(job["id"])
                except Exception as exc:
                    message = str(exc) if isinstance(exc, (ValueError, RuntimeError)) else "Local generation failed. See Studio logs."
                    repository.alter_job(job["id"], {"state": "error", "error": message[:400]}, preserve_stop=False)
                    traceback.print_exc()
                finally:
                    with self.lock:
                        if self.active == token:
                            self.active = None

            Thread(target=work, daemon=True, name="film-director").start()

    def recover(self, scope, repository):
        with self.lock:
            state, job = repository.snapshot()
            if job and job["state"] in ACTIVE and self.active != (scope, job["id"]):
                job = repository.alter_job(job["id"], {"state": "paused", "error": None}, preserve_stop=False)
            return state, job


class Director:
    def __init__(self, scope, repository: DirectorRepository, engine: DirectorEngine,
                 media: DirectorTimeline, planner, lane, stages=None):
        self.scope, self.repo, self.engine, self.media, self.planner, self.lane = scope, repository, engine, media, planner, lane
        self.stages = stages

    def shot_signature(self, shot, style):
        value = shot.key(style)
        if shot.workflow:
            digest = self.repo.graph_revision(shot.workflow)["digest"]
            if digest:
                value = stable_hash([value, digest])
        return self.stages.shot_signature(shot, style, value) if self.stages else value

    def shot_rows(self, plan, state):
        rows = shot_status(plan, state["takes"], state["accepted"], self.shot_signature)
        for shot, row in zip(plan.shots, rows):
            row["quality"] = quality(row["take"], self.shot_signature(shot, plan.style), state.get("reviews", {}))
        return rows

    def export_signature(self):
        return self.stages.export_signature() if self.stages else None

    def read(self):
        state, job = self.lane.recover(self.scope, self.repo)
        plan = Plan.parse(state["plan"]) if state["plan"] else None
        rows = self.shot_rows(plan, state) if plan else []
        export = state["export"]
        current = bool(export and all(row["state"] in READY for row in rows) and
                       export.get("assembly") == 2 and state["revision"] == export["revision"] and
                       export.get("stageSignature") == self.export_signature() and
                       {key: value["id"] for key, value in state["takes"].items()} == export["takes"])
        review = review_settings(state)
        if review["enabled"] and any(row["quality"]["state"] != "approved" for row in rows):
            current = False
        return {"plan": state["plan"], "revision": state["revision"], "shots": rows, "run": job,
                "export": export, "exportCurrent": current, "review": review}

    def parse(self, payload):
        if payload.get("mode") == "timed":
            return {"shots": timed_script(payload.get("script"))}
        if payload.get("mode") != "story":
            raise film_error("Choose a timed script or a plain story.", "director_plan")
        story = required_text(payload.get("script"), 8000)
        look = payload.get("style", "")
        if look:
            story = required_text(look, 1300) + "\n\nSTORY:\n" + story
        spans = equal_spans(payload.get("seconds"), payload.get("shotSeconds"))
        result = (self.planner.draft(story, spans, payload["captionLanguage"]) if payload.get("captionLanguage")
                  else self.planner.draft(story, spans))
        return {"shots": [
            {"id": uuid4().hex, "seconds": end - start, "prompt": required_text(shot["prompt"], 2200),
             "caption": required_text(shot["caption"], 280) if shot.get("caption", "").strip() else ""}
            for (start, end), shot in zip(spans, result, strict=True)]}

    def save(self, payload):
        self.lane.recover(self.scope, self.repo)
        plan = Plan.parse(payload.get("plan"))
        if plan.treatment == "clip":
            from film_direction_routes import check_master
            check_master(self, plan)
        self.repo.save_plan(plan, revision(payload, optional=True))
        return self.read()

    def select(self, payload):
        self.lane.recover(self.scope, self.repo)
        self.repo.select_take(identifier(payload.get("shot"), "Invalid shot ID."),
                              revision(payload, "take"), revision(payload), revision(payload, "expectedTake", True))
        return self.read()

    def accept(self, payload):
        self.lane.recover(self.scope, self.repo)
        self.repo.accept(identifier(payload.get("shot"), "Invalid shot ID."),
                         [revision(payload, "take"), revision(payload, "previousTake")], revision(payload))
        return self.read()

    def capture(self, payload):
        # The take is immutable even while another take is rendering.
        id = revision(payload, "take")
        take = self.repo.take(id)
        index = integer(payload.get("index"), 0, take["frames"] - 1, "Choose a frame within the displayed shot.")
        with self.repo.staging() as work:
            clip = self.repo.verified(take["sha256"], take["url"])
            output = work / "frame.png"
            self.media.frame(clip, index + take.get("first", {}).get("sourceFrameIndex", 1), output)
            return {"asset": self.repo.publish_frame(work, output.stat().st_size, f"Frame {index + 1} - {id[:8]}.png")}

    def review_mode(self, payload):
        self.lane.recover(self.scope, self.repo)
        enabled = payload.get("enabled")
        if type(enabled) is not bool:
            raise film_error("Choose whether to review takes before assembly.", "director_review")
        self.repo.update_review(revision(payload), revision(payload, "expectedReviewRevision", True), enabled=enabled)
        return self.read()

    def review_take(self, payload):
        state, _ = self.lane.recover(self.scope, self.repo)
        plan = Plan.parse(state["plan"])
        shot_id = identifier(payload.get("shot"), "Invalid shot ID.")
        take_id = revision(payload, "take")
        shot = next((shot for shot in plan.shots if shot.id == shot_id), None)
        take = state["takes"].get(shot_id)
        if not shot or not take or take["id"] != take_id:
            raise film_error("Review the current take of this shot.", "director_review", 409)
        signature = self.shot_signature(shot, plan.style)
        if take["signature"] != signature:
            raise film_error("Generate the edited shot before reviewing it.", "director_review", 409)
        self.repo.verified(take["sha256"], take["url"])
        record = verdict(payload) | {"id": uuid4().hex, "shot": shot_id, "take": take_id,
                                    "signature": signature, "sha256": take["sha256"],
                                    "created": datetime.now(timezone.utc).isoformat()}
        self.repo.update_review(revision(payload), revision(payload, "expectedReviewRevision", True), record=record)
        return self.read()

    def start(self, payload, mode):
        expected = revision(payload)
        state, _ = self.lane.recover(self.scope, self.repo)
        if expected != state["revision"]:
            raise film_error("Save or reload the plan before starting.", "revision_conflict", 409)
        plan = Plan.parse(state["plan"])
        retry = mode == "retry-rejected"
        selected = None
        if retry:
            if not review_settings(state)["enabled"]:
                raise film_error("Enable take review before retrying rejected takes.", "director_review", 409)
            if revision(payload, "expectedReviewRevision", True) != review_settings(state)["revision"]:
                raise film_error("The quality review changed. Reload before retrying.", "revision_conflict", 409)
            selected = [row["id"] for row in self.shot_rows(plan, state) if row["quality"]["state"] == "rejected"]
            if not selected:
                raise film_error("There are no current rejected takes to retry.", "director_review", 409)
            if payload.get("shot") is not None or payload.get("keepEnd", False):
                raise film_error("Retry rejected takes uses the saved review selection.", "director_review")
            if self.stages:
                from stage_settings import select_spec
                if any(cfg["enabled"] and select_spec(sid, cfg["template"])["mode"] != "local"
                       for sid, cfg in self.stages.settings.items()):
                    raise film_error("Batch retry requires local stages. Use individual shot generation with run approval for external stages.",
                                     "director_review_local", 409)
            mode = "render"
        shot_id = payload.get("shot")
        keep_end = payload.get("keepEnd", False)
        if type(keep_end) is not bool:
            raise film_error("Choose whether to reuse the existing end frame.")
        if shot_id is not None:
            identifier(shot_id, "Invalid shot ID.")
            if shot_id not in {shot.id for shot in plan.shots}:
                raise film_error("Shot not found in this plan.", "director_shot", 404)
        if keep_end and shot_id is None:
            raise film_error("Choose a shot before preserving its end frame.")
        if self.stages:
            if selected:
                for chosen in selected:
                    self.stages.prepare(self, payload | {"shot": chosen}, mode, plan, state, chosen, False)
            else:
                self.stages.prepare(self, payload, mode, plan, state, shot_id, keep_end)
        if mode == "render":
            if self.stages:
                self.stages.available(self.engine)
            else:
                self.engine.available()
        elif mode == "export":
            self.require_ready(plan, state)
        if mode not in {"render", "export"}:
            raise ValueError("Invalid Director operation.")
        job = {"id": uuid4().hex, "mode": mode, "state": "running", "revision": expected,
               "total": len(selected) if selected else 1 if shot_id else len(plan.shots),
               "done": 0, "shot": None, "error": None, "phase": mode,
               "reviewRevision": review_settings(state)["revision"]}
        if selected:
            job["selection"] = selected
        if self.stages:
            job["stages"] = self.stages.job_receipt()
        work = (lambda id: self.run(id, plan, expected, shot_id, keep_end, selected)) if mode == "render" else (
                lambda id: self.finish_export(id, plan, expected))
        self.lane.start(self.scope, job, self.repo, work, expected,
                        {key: item["id"] for key, item in state["takes"].items()})
        return self.read()

    def pause(self, payload):
        id = revision(payload, "run")
        with self.lane.lock:
            _, job = self.lane.recover(self.scope, self.repo)
            if job and job["id"] == id and job["state"] == "running" and job["phase"] == "render":
                self.repo.alter_job(id, {"state": "stopping"})
        return self.read()

    def step(self, id, fields=None):
        job = self.repo.alter_job(id, fields or {})
        if job is None:
            return False
        if job["state"] == "stopping":
            self.repo.alter_job(id, {"state": "paused"}, preserve_stop=False)
            return False
        return True

    def run(self, id, plan, expected, only, keep_end, selected=None):
        completed = 0
        for index, shot in enumerate(plan.shots):
            if (only and shot.id != only) or (selected is not None and shot.id not in selected):
                continue
            if not self.step(id, {"shot": shot.id, "done": completed}):
                return
            state, _ = self.repo.snapshot()
            rows = self.shot_rows(plan, state)
            if only or selected is not None or rows[index]["state"] not in READY:
                self.render_shot(plan, index, state, expected, keep_end)
            completed += 1
        if not self.step(id, {"shot": None, "done": completed}):
            return
        state, _ = self.repo.snapshot()
        if only or selected is not None or review_settings(state)["enabled"]:
            phase = "review" if review_settings(state)["enabled"] else "render"
            self.repo.alter_job(id, {"state": "completed", "phase": phase}, preserve_stop=False)
        else:
            self.finish_export(id, plan, expected)

    def pin(self, ref, side):
        frame, url = self.repo.pin(ref, "image/png", 32 * 1024 * 1024, True)
        return frame, {"type": side, "url": url, "sha256": frame.sha256, "reference": ref.dto()}

    def from_take(self, take, side):
        image = take[side]
        return LocalFrame(self.repo.verified(image["sha256"], image["url"]), image["sha256"]), (
            image | {"type": "previous" if side == "last" else "previous-take",
                     "shotId": take["shotId"], "takeId": take["id"]})

    def file_record(self, directory, name, key):
        return {"url": f"/media/{key}/{name}", "sha256": self.repo.digest(directory / name)}

    def shot_guides(self, plan, index, state, keep_end, *, apply_stages=True):
        shot = plan.shots[index]
        first, start, last, end = None, None, None, None
        previous = plan.shots[index - 1] if index else None
        old = state["takes"].get(shot.id)
        if shot.first:
            first, start = self.pin(shot.first, "first")
        elif previous:
            prior_take = state["takes"].get(previous.id)
            if not prior_take:
                raise film_error("Generate the previous shot or choose a first frame.", "director_reference", 409)
            first, start = self.from_take(prior_take, "last")
        elif keep_end and old:
            first, start = self.from_take(old, "first")
        if shot.last:
            last, end = self.pin(shot.last, "last")
        elif keep_end and old:
            last, end = self.from_take(old, "last")
            end["type"] = "previous-take-end"
        if self.stages and apply_stages:
            return self.stages.guides(self, shot, first, start, last, end)
        return first, start, last, end

    def render_shot(self, plan, index, state, expected, keep_end):
        shot = plan.shots[index]
        first, start, last, end = self.shot_guides(plan, index, state, keep_end)
        options = {"workflow": self.repo.graph_revision(shot.workflow)} if shot.workflow else {}
        id = uuid4().hex
        with self.repo.staging() as work:
            ready = work / "take"
            ready.mkdir()
            evidence = (self.stages.render_shot(self.engine, ready, id, shot, plan.style, first, last, **options)
                        if self.stages else self.engine.render(ready, id, shot, plan.style, first, last, **options))
            clip = ready / "clip.mp4"
            first_index = 0 if shot.clip_audio else 1
            options = {"first_index": 0, "visible_frames": shot.play_frames} if shot.clip_audio else {}
            if shot.treatment == "shorts":
                from film_direction_values import SHORTS_TAKE_SIZE
                options["expected_size"] = SHORTS_TAKE_SIZE
            info = self.media.inspect_take(clip, shot.frames, ready, **options)
            comparison = {"portrait": True} if shot.treatment == "shorts" else {}
            take = {
                "id": id, "shotId": shot.id, "signature": self.shot_signature(shot, plan.style), "planRevision": expected,
                "prompt": shot.prompt, "seed": evidence["seed"], "elapsedSeconds": evidence["elapsedSeconds"],
                "start": start, "end": end, "engine": evidence,
                "firstDifference": self.media.difference(first.path, ready / "first.png", ready, **comparison) if first else None,
                "lastDifference": self.media.difference(last.path, ready / "last.png", ready, **comparison) if last else None,
                "first": self.file_record(ready, "first.png", id) | {"frameIndex": 0, "sourceFrameIndex": first_index, "timestamp": 0},
                "last": self.file_record(ready, "last.png", id) | {"frameIndex": shot.play_frames - 1,
                    "sourceFrameIndex": first_index + shot.play_frames - 1, "timestamp": (shot.play_frames - 1) / info["fps"]},
                **self.file_record(ready, "clip.mp4", id), **info,
            }
            self.repo.publish_take(ready, take, expected)

    def require_ready(self, plan, state):
        rows = self.shot_rows(plan, state)
        if any(row["state"] not in READY for row in rows):
            raise film_error("Generate pending shots or review their joins before exporting.", "director_incomplete", 409)
        require_approved(rows, state)

    def finish_export(self, id, plan, expected):
        if not self.step(id, {"phase": "export", "done": len(plan.shots), "shot": None}):
            return
        state, _ = self.repo.snapshot()
        self.require_ready(plan, state)
        take_ids = {key: value["id"] for key, value in state["takes"].items()}
        current = state["export"]
        signature = self.export_signature()
        if (current and current.get("assembly") == 2 and current["revision"] == expected and current["takes"] == take_ids
                and current.get("stageSignature") == signature):
            self.repo.verified(current["sha256"], current["url"])
            if current.get("subtitleUrl"):
                self.repo.verified(current["subtitleSha256"], current["subtitleUrl"])
            for item in (*current.get("audioExports", []), *current.get("stageArtifacts", [])):
                self.repo.verified(item["sha256"], item["url"])
        else:
            cut = plan.cut(state["takes"])
            paths = {take["id"]: (self.repo.verified(take["sha256"], take["url"]), "video") for take in state["takes"].values()}
            if plan.soundtrack:
                entry, _ = self.repo.pin(plan.soundtrack, ("audio/wav", "audio/mpeg"), 128 * 1024 * 1024, True)
                paths[plan.soundtrack.asset] = (entry.path, "audio")
            with self.repo.staging() as work:
                output = work / "out"
                output.mkdir()
                receipt = (self.stages.assemble(self, plan, cut, paths, work, output) if self.stages
                           else self.media.render(cut, paths, work, output))
                export_id = uuid4().hex
                if plan.treatment == "shorts":
                    receipt.update(treatment="shorts", aspectRatio=cut.ratio)
                if signature is not None:
                    receipt["stageSignature"] = signature
                for field in ("stageArtifacts", "audioExports"):
                    for item in receipt.get(field, []):
                        if item.get("file"):
                            item["url"] = f'/media/{export_id}/{item["file"]}'
                srt = self.file_record(output, "subtitles.srt", export_id) if (output / "subtitles.srt").exists() else None
                receipt.update(self.file_record(output, "film.mp4", export_id), id=export_id, revision=expected, assembly=2,
                               takes=take_ids, bytes=(output / "film.mp4").stat().st_size,
                               subtitleUrl=srt["url"] if srt else None, subtitleSha256=srt["sha256"] if srt else None)
                if review_settings(state)["enabled"]:
                    receipt["qualityReview"] = {"revision": review_settings(state)["revision"],
                        "records": {row["id"]: row["quality"]["record"]["id"] for row in self.shot_rows(plan, state)}}
                self.repo.publish_export(output, receipt)
        self.repo.alter_job(id, {"state": "completed"}, preserve_stop=False)
