from project_core import WorkspaceError


def require(ok, message="Invalid request fields.", code="h3_input", status=422):
    if not ok:
        raise WorkspaceError(message, code, status)


def change(project, payload, digest, jobs):
    require(payload.get("projectId") == project, "Wrong Film.", "h3_input", 403)
    action = payload.get("action")
    require(action in ("install", "cancel"))
    fields = {"projectId", "action", "digest"}
    require(set(payload) == (fields | {"consent"} if action == "install" else fields))
    require(payload["digest"] == digest, "Refresh model revision.", "h3_stale", 409)
    if action == "install":
        require(payload["consent"] is True, "Confirm download.", "h3_consent", 403)
        jobs.start(project, digest, digest)
    else:
        jobs.cancel(project, digest)
