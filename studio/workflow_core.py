"""Fixed workflow operations. Bound to a project and immutable source keys."""
from dataclasses import dataclass
from typing import Protocol

from project_core import WorkspaceError

# Extra slots repeat the final input type for ordered clip lists.
MAX_INPUTS = {"assemble": 12, "publisher-preview": 6, "publisher-preview-audio": 6}
RECIPES = {
    "verify": ("video audio image",), "phone": ("video",), "conform": ("video",),
    "frame": ("video",), "sheet": ("video",), "excerpt": ("video audio",),
    "assemble": ("video", "video"), "soundtrack": ("video", "audio"),
    "replace-ending": ("video", "video"), "publisher-preview": ("video", "video"),
    "publisher-preview-audio": ("video", "video"),
    "extract": ("video",), "track": ("audio",),
}


@dataclass(frozen=True)
class Job:
    project: str
    recipe: str
    inputs: tuple[str, ...]
    start_ms: int = 0
    length_ms: int = 0
    cut_frame: int = 0


class Library(Protocol):
    def sources(self) -> dict: ...
    def execute(self, job: Job, rows: list) -> dict: ...


def run(project_id, payload, library: Library):
    if not isinstance(payload, dict) or not project_id or payload.get("projectId") != project_id:
        raise WorkspaceError("Open the selected project again.", "invalid_scope", 409)
    recipe = payload.get("recipe")
    if not isinstance(recipe, str) or recipe not in RECIPES:
        raise WorkspaceError("Choose a supported workflow.", "workflow_recipe")
    expected = RECIPES[recipe]
    keys = payload.get("inputs")
    if (type(keys) is not list or not len(expected) <= len(keys) <= MAX_INPUTS.get(recipe, len(expected))
            or any(not isinstance(key, str) or not 1 <= len(key) <= 120 for key in keys)):
        raise WorkspaceError("Choose the required media.", "workflow_source")
    allowed = {"recipe", "inputs", "projectId"}
    start, length = 0, 0
    cut = 0
    if recipe == "excerpt":
        allowed.update(("startMs", "lengthMs"))
        start, length = payload.get("startMs"), payload.get("lengthMs")
        if (type(start) is not int or type(length) is not int or not 0 <= start < 3600000
                or not 100 <= length <= 600000):
            raise WorkspaceError("Choose a start and duration.", "workflow_range")
    elif recipe == "replace-ending":
        allowed.add("cutFrame")
        cut = payload.get("cutFrame")
        if type(cut) is not int or not 1 <= cut < 600 * 24:
            raise WorkspaceError("Enter the number of opening frames to keep.", "workflow_cut")
        if keys[0] == keys[1]:
            raise WorkspaceError("Choose a separate video for the ending.", "workflow_source")
    if set(payload) != allowed:
        raise WorkspaceError("Unexpected workflow parameters.", "workflow_recipe")
    sources = library.sources()
    rows = []
    for i, key in enumerate(keys):
        row = sources.get(key)
        if not row or row["type"] not in expected[min(i, len(expected)-1)].split():
            raise WorkspaceError("The selected revision is unavailable.", "workflow_source", 409)
        rows.append(row)
    return library.execute(Job(project_id, recipe, tuple(keys), start, length, cut), rows)
