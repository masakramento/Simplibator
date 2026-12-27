"""One-off local Director takes. Never update shared settings or the saved graph revision."""
from contextlib import nullcontext
import re
import secrets
from time import monotonic, sleep
from urllib.parse import urlencode

import bridges
from director_engine import LtxDirector, english_prompt
from film_action_workflows import Recipe, h3_graph
from film_core import film_error
from film_direction_values import native_size
from film_profile_runtime import installation, service
from film_profiles import Profile


def select_engine(director, request, mode):
    """Called on a fresh request-scoped Director before it enqueues one shot."""
    if "takeWorkflow" not in request:
        return
    if mode != "render" or not request.get("shot") or request.get("nightMode"):
        raise film_error("A workflow override requires a single shot.", "action_scope", 422)
    if director.stages.settings["video"]["template"] not in ("ltx-default", "ltx-custom"):
        raise film_error("Select a local video template first.", "action_local", 422)
    recipe = Recipe.parse(request["takeWorkflow"])
    director.engine = ActionEngine(director.scope, director.repo, request["shot"], recipe)


def run_graph(endpoint, project, graph, take_id, work):
    body = {"prompt": graph, "client_id": project, "extra_data": {"project_id": project}}
    job = bridges.read_json(endpoint + "/prompt", body, timeout=40)["prompt_id"]
    for _ in range(3600):
        item = bridges.read_json(endpoint + "/history/" + job, timeout=60).get(job)
        if item:
            break
        sleep(1)
    else:
        raise RuntimeError("The shot timed out. Check the local queue before another attempt.")
    if not item["status"].get("completed"):
        raise RuntimeError("Local video generation failed. Check ComfyUI for this take.")
    file = next((f for group in item["outputs"]["75"].values() if isinstance(group, list)
                 for f in group if isinstance(f, dict) and f.get("subfolder") == "StudioDirector"
                 and f.get("type") == "output" and re.fullmatch(take_id + r"_\d+_?\.mp4", f.get("filename", ""))), None)
    if not file:
        raise RuntimeError("The local engine returned no matching MP4.")
    query = urlencode({k: file[k] for k in ("filename", "subfolder", "type")})
    with bridges.HTTP.open(endpoint + "/view?" + query, timeout=90) as stream:
        with (work / "clip.mp4").open("xb") as target:
            while block := stream.read(1024 * 1024):
                if target.write(block) != len(block) or target.tell() > 128 * 1024 * 1024:
                    raise RuntimeError("Could not save this take within the local size limit.")
    return job


class ActionEngine:
    def __init__(self, project, repo, shot_id, recipe):
        self.project, self.repo, self.shot_id, self.recipe = project, repo, shot_id, recipe
        self.ltx = LtxDirector(Profile("int8", "gemma-int8", "auto"), repo) if recipe.model == "ltx" else None

    def available(self):
        installation()
        self.recipe.verify()
        if self.ltx:
            self.ltx.profile.files(strict=True)
        else:
            from h3_pack import verify_director
            verify_director()

    def prepare(self, endpoint, work, take_id, shot, style, first, last, audio, adapter):
        if self.ltx:
            _, graph, prompt, seed, uploads = self.ltx.prepare_graph(
                take_id, shot, style, first, last, endpoint=endpoint, adapter=adapter, clip_audio=audio)
            prompt = self.recipe.prompt(prompt)
            graph["364"]["inputs"]["text"] = prompt
            return self.recipe.attach(graph), prompt, seed, uploads
        prompt = shot.bound_prompt(style)
        if not prompt:
            prompt = english_prompt(style, shot.action_text(), shot.frames, shot.treatment)
            if shot.clip_audio:
                from film_clip_engine import prompt_for
                prompt += " " + prompt_for(shot.clip_audio.preset)
        seed = shot.seed if shot.seed is not None else secrets.randbits(48)
        uploads = [bridges.upload_reference(f.path, f.sha256, endpoint=endpoint) if f else None for f in (first, last)]
        graph = h3_graph(self.recipe, prompt, seed, "StudioDirector/" + take_id, shot.frames,
                         native_size(shot.treatment), *uploads, audio)
        return graph, self.recipe.prompt(prompt), seed, uploads

    def render(self, work, take_id, shot, style, first, last, workflow=None):
        if shot.id != self.shot_id:
            raise film_error("The selected shot changed.", "action_scope", 409)
        if shot.adapter and not self.ltx:
            raise film_error("An LTX character adapter cannot be used with MiniMax H3.", "action_character", 422)
        from film_shot_lora import alias
        character = alias(self.repo, shot.adapter) if shot.adapter else nullcontext(None)
        started = monotonic()
        with bridges.GPU_LOCK, character as adapter, service("action") as (endpoint, runtime):
            audio = None
            if shot.clip_audio:
                from film_clip_engine import prepare
                audio = prepare(self.repo, shot, work, take_id, endpoint)
            graph, prompt, seed, uploads = self.prepare(
                endpoint, work, take_id, shot, style, first, last, audio, adapter)
            job = run_graph(endpoint, self.project, graph, take_id, work)
        inputs = dict(start=uploads[0], end=uploads[1])
        if audio:
            inputs["clipAudio"] = audio
        return dict(profile=f"action-{self.recipe.model}-{self.recipe.preset}-v1",
                    model=graph["384" if self.ltx else "1"]["inputs"]["unet_name"],
                    projectId=self.project, takeWorkflow=self.recipe.receipt(), workflow=graph,
                    jobId=job, seed=seed, effectivePrompt=prompt, inputs=inputs, runtime=runtime,
                    elapsedSeconds=round(monotonic() - started, 3),
                    **({"characterAdapter": adapter} if adapter else {}))
