"""Local video request options and the optional creative preset."""

from dataclasses import dataclass

from project_core import PROJECT_ID, WorkspaceError

MAX_FIRST_FRAME_BYTES = 32 * 1024 * 1024


@dataclass(frozen=True)
class FrameReference:
    asset: str
    revision: str


@dataclass(frozen=True)
class VideoOptions:
    preset: str = "standard"
    first_frame: FrameReference | None = None

    @classmethod
    def parse(cls, raw):
        if not isinstance(raw, dict) or raw.keys() - {"preset", "firstFrame"}:
            raise WorkspaceError("Choose a video preset and an optional first frame.", "video_options")
        preset = raw.get("preset", "standard")
        if preset not in ("standard", "cartoon"):
            raise WorkspaceError("Unknown video preset.", "video_options")
        frame = raw.get("firstFrame")
        if frame is None:
            return cls(preset)
        if not isinstance(frame, dict) or frame.keys() != {"asset", "revision"} or any(
            not isinstance(value, str) or PROJECT_ID.fullmatch(value) is None for value in frame.values()
        ):
            raise WorkspaceError("Choose an exact revision of a project image.", "video_first_frame")
        return cls(preset, FrameReference(frame["asset"], frame["revision"]))


def motion_prompt(prompt, preset, image_conditioned):
    if preset != "cartoon":
        return prompt
    opening = ("The characters from the first frame move in the illustrated style of that image. "
               if image_conditioned else
               "A bright animated short with clear silhouettes, warm colors and expressive poses. ")
    return (opening + "The movement has a quick anticipation, a readable main action and a clear finish. "
            + prompt)
