"""Notice-only H3 route tests with no real downloads."""
from email.message import Message
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import h3_routes
from project_core import WorkspaceError


class H3AccessTest(unittest.TestCase):
    def test_scoped_consent(self):
        headers = Message()
        headers["Host"] = "127.0.0.1:8191"
        headers["Origin"] = "http://" + headers["Host"]
        project = SimpleNamespace(kind="film", id="a"*32, prefix="/p/a/")
        handler = SimpleNamespace(project=project, server=object(), headers_received=headers)
        action = dict(projectId=project.id, digest="rev", action="install", consent=True)
        with patch.object(h3_routes.h3_pack, "describe", return_value={"digest":"rev"}), patch.object(h3_routes, "JOBS") as jobs:
            h3_routes.handle(handler)
            for bad in (dict(projectId="b"*32), dict(consent=1), dict(consent=False),
                        dict(digest="old"), dict(replyHash="private"), dict(action="decision")):
                with self.assertRaises(WorkspaceError):
                    h3_routes.handle(handler, action | bad)
            jobs.start.assert_not_called()
            h3_routes.handle(handler, action)
            jobs.start.assert_called_once_with(project.id, "rev", "rev")
            headers.replace_header("Origin", "https://example.org")
            with self.assertRaises(WorkspaceError):
                h3_routes.handle(handler, action)
