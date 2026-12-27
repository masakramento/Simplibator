"""Pin a selected character's video and rig, then bind a reviewed imported motion.

This file does not run Unreal or claim that an imported clip was reconstructed
from its reference video. Capture and retargeting remain an external workflow.
"""
from uuid import uuid4

from director_core import MediaRef, stable_hash
from film_characters import CharacterLibrary, MAX_BYTES
from film_core import film_error, identifier
from project_core import text
from store import Conflict, now


VIDEO_TYPES = ("video/mp4", "video/webm")
MAX_MOTIONS = 100


def reference(value, version_key="revision"):
    if not isinstance(value, dict) or set(value) != {"asset", version_key}:
        raise film_error("Choose an exact project asset revision.", "motion_reference")
    return {"asset": identifier(value["asset"], "Choose a project asset."),
            version_key: identifier(value[version_key], "Choose a saved revision.")}


class CharacterMotion:
    def __init__(self, repo):
        self.repo = repo
        self.characters = CharacterLibrary(repo)

    def rig(self, ref):
        ref = reference(ref)
        entry = self.repo.store.read_version(ref["asset"], ref["revision"])
        if entry.get("kind") != "skeleton3d":
            raise film_error("Choose a skeleton from this project's animation library.", "motion_rig")
        current = self.repo.store.read_version(ref["asset"])
        if current["id"] != ref["revision"]:
            raise Conflict("The target skeleton changed. Prepare a new motion request.")
        rig = entry["skeleton3d"]
        if not rig.get("bones"):
            raise film_error("The target skeleton has no bones.", "motion_rig")
        model = self.repo.path(rig["model"])
        return {**ref, "name": rig["name"], "sha256": stable_hash(rig),
                "modelUrl": rig["model"], "modelSha256": self.repo.digest(model)}

    def video(self, ref):
        ref = reference(ref)
        pinned, url = self.repo.pin(MediaRef.parse(ref), VIDEO_TYPES, MAX_BYTES, True)
        item = self.repo.media.find(ref["asset"], ref["revision"])
        return {**ref, "name": item["name"], "url": url, "sha256": pinned.sha256}

    def read(self, character_id):
        from unreal_mocap import inspect_unreal
        character = self.characters.get(character_id)
        rigs, clips = [], []
        # Only current, project-owned revisions are offered. Bind also accepts a
        # specific historical clip revision, but never a changed target rig.
        with self.repo.store.connection() as con:
            rows = con.execute("""SELECT assets.id AS asset, assets.current AS revision, versions.data
                FROM assets JOIN versions ON versions.id=assets.current
                WHERE assets.category IN ('skeleton3d','animation') ORDER BY assets.rowid""")
            import json
            for row in rows:
                data = json.loads(row["data"])
                if data.get("kind") == "skeleton3d":
                    rig = data["skeleton3d"]
                    rigs.append({"asset": row["asset"], "revision": row["revision"],
                                 "name": rig["name"], "bones": len(rig["bones"])})
                elif data.get("kind") == "animation":
                    clip = data["animation"]
                    clips.append({"asset": row["asset"], "version": row["revision"],
                                  "rigId": clip["rigId"], "name": clip["name"],
                                  "duration": clip["duration"], "trackCount": len(clip["tracks"])})
        return {"character": character, "rigs": rigs, "clips": clips,
                "integration": {**inspect_unreal(), "automaticCapture": False}}

    def prepare(self, character_id, payload):
        source_ref = reference(payload.get("asset"))
        rig_ref = reference(payload.get("targetRig"))

        def append(body):
            motions = body.setdefault("motions", [])
            if len(motions) >= MAX_MOTIONS:
                raise film_error("This character already has 100 motion requests.", "motion_limit")
            # Run validation while the character transaction owns the write lock.
            source, rig = self.video(source_ref), self.rig(rig_ref)
            motions.append({"id": uuid4().hex, "state": "prepared", "created": now(),
                            "characterRevision": payload["revision"],
                            "source": source, "targetRig": rig, "binding": None})

        self.characters.mutate(character_id, payload.get("revision"), append)
        return self.read(character_id)

    def bind(self, character_id, payload):
        motion_id = identifier(payload.get("motionId"), "Choose a prepared motion request.")
        clip_ref = reference(payload.get("clip"), "version")
        if not isinstance(payload.get("toolVersion"), str) or not payload["toolVersion"].strip():
            raise film_error("Enter the tool and version used to create or retarget this clip.", "motion_tool_version")
        tool_version = text(payload.get("toolVersion", ""), 160)
        note = text(payload.get("note", ""), 1000, multiline=True)

        def change(body):
            motion = next((m for m in body.get("motions", []) if m["id"] == motion_id), None)
            if motion is None:
                raise film_error("This motion request does not belong to this character.", "motion_missing", 404)
            if motion["state"] != "prepared":
                raise Conflict("This request already has a bound clip. Prepare a new request for another result.")
            source = self.video({k: motion["source"][k] for k in ("asset", "revision")})
            if source["sha256"] != motion["source"]["sha256"]:
                raise film_error("The source video changed. Prepare a new request.", "motion_source")
            target = self.rig({k: motion["targetRig"][k] for k in ("asset", "revision")})
            if target != motion["targetRig"]:
                raise film_error("The target skeleton or model changed.", "motion_rig")
            entry = self.repo.store.read_version(clip_ref["asset"], clip_ref["version"])
            clip = entry.get("animation")
            if entry.get("kind") != "animation" or not isinstance(clip, dict):
                raise film_error("Choose an imported animation clip.", "motion_clip")
            if clip.get("rigId") != target["asset"]:
                raise film_error("Retarget the clip to the exact selected skeleton first.", "motion_rig")
            if not clip.get("tracks") or not any(track.get("times") for track in clip["tracks"]):
                raise film_error("The selected animation has no motion tracks.", "motion_clip")
            motion["state"] = "bound"
            motion["binding"] = {"clip": clip_ref, "sha256": stable_hash(clip),
                                 "name": clip["name"], "toolVersion": tool_version,
                                 "toolVersionVerified": False, "note": note, "boundAt": now(),
                                 "verification": "imported-clip-only"}

        self.characters.mutate(character_id, payload.get("revision"), change)
        return self.read(character_id)
