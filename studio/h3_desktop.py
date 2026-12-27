"""Cancellable H3 installation. No email, credentials or application records."""
import threading
from h3_access import require
from project_core import WorkspaceError


class Cancelled(RuntimeError):
    pass


class InstallJobs:
    """One desktop pack writer. Only its initiating Film can see progress or cancel."""
    def __init__(self, install):
        self.install = install
        self.lock = threading.Lock()
        self.active = None
        self.jobs = {}

    def read(self, project, uid):
        with self.lock:
            return self.jobs.get((project, uid))

    def start(self, project, uid, digest):
        owner = (project, uid)
        with self.lock:
            require(self.active is None, "A pack installation is running.", "h3_busy", 409)
            self.active = owner
            self.jobs[owner] = dict(state="running", name="", done=0, total=0)
            try:
                threading.Thread(target=self.worker, args=(owner, digest), daemon=True,
                                 name="h3-install").start()
            except RuntimeError:
                self.active = None
                self.jobs.pop(owner)
                raise

    def cancel(self, project, uid):
        with self.lock:
            require(self.active == (project, uid), "No matching installation.", "h3_stale", 409)
            self.jobs[self.active] = dict(self.jobs[self.active], state="cancelling")

    def worker(self, owner, digest):
        def progress(name, done, total):
            with self.lock:
                if self.jobs[owner]["state"] == "cancelling":
                    raise Cancelled()
                self.jobs[owner] = dict(state="running", name=name, done=done, total=total)

        try:
            progress("", 0, 0)
            info = self.install(expected_digest=digest, consent=True, progress=progress)
            result = dict(state="complete", downloadedBytes=info["downloadedBytes"])
        except Cancelled:
            result = dict(state="cancelled")
        except WorkspaceError as exc:
            result = dict(state="failed", error=str(exc))
        except Exception:
            result = dict(state="failed", error="Unable to install the model pack.")
        with self.lock:
            self.jobs[owner] = self.jobs[owner] | result
            self.active = None
