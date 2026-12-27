"""Local Film installer. No licensing evidence collection."""
import h3_pack
from h3_access import change, require
from h3_desktop import InstallJobs

JOBS = InstallJobs(h3_pack.install)


def handle(handler, payload=None):
    project = handler.project
    require(project.kind == "film" and project.prefix, "Open a Film.", "film_project_required", 404)
    require(not getattr(handler.server, "recovery", False), "Unavailable in recovery.", "recovery_workspace", 403)
    if payload is not None:
        headers = handler.headers_received
        require(headers.get_all("Origin", []) == ["http://" + headers["Host"]],
                "Use the local Studio page.", "h3_origin", 403)
    pack = h3_pack.describe()
    if payload is not None:
        change(project.id, payload, pack["digest"], JOBS)
    return dict(projectId=project.id, pack=pack, job=JOBS.read(project.id, pack["digest"]))
