"""Loopback signaling with optional, explicitly approved mobile ICE for one link."""

import asyncio
import json
import os
from pathlib import Path
import re
import secrets
from threading import Event, Lock, Thread

from peer_library import PeerLibrary
from peer_trust import PhoneTrust
from peer_media import MediaLibrary
from peer_previews import PreviewStore
from project_core import WorkspaceError
import peer_setup
import assistant_policy

REMOTE = "https://simplibator.com"
REMOTE_RELAY = "turn.simplibator.com"


def _relay_host():
    """Pin the destination locally before claiming a code. Never trust a browser-supplied host."""
    host = os.environ.get("STUDIO_HUB_TURN_HOST")
    if host is None and os.environ.get("LOCALAPPDATA"):
        pin = Path(os.environ["LOCALAPPDATA"]) / "SimplyHub" / "mobile-turn-host.txt"
        try:
            if pin.is_absolute() and pin.is_file() and pin.stat().st_size <= 256:
                host = pin.read_text(encoding="ascii").removesuffix("\n")
        except (OSError, UnicodeError):
            pass
    if (not host or len(host) > 253 or not re.fullmatch(
            r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", host, re.ASCII | re.I)):
        raise WorkspaceError("Configure the trusted mobile relay on this PC first.", "relay", 409)
    return host.lower()


def _ice_servers(data, host):
    from aiortc import RTCIceServer

    stun = f"stun:{host}:3478"
    urls = [f"turn:{host}:3478?transport=udp", f"turn:{host}:3478?transport=tcp",
            f"turns:{host}:5349?transport=tcp"]
    servers = data.get("iceServers") if isinstance(data, dict) else None
    if (not isinstance(servers, list) or len(servers) != 2 or servers[0] != {"urls": stun}
            or not isinstance(servers[1], dict) or servers[1].get("urls") != urls):
        raise ValueError("Unexpected mobile relay configuration.")
    user, password = servers[1].get("username"), servers[1].get("credential")
    if not all(isinstance(v, str) and re.fullmatch(r"[!-~]{1,256}", v) for v in (user, password)):
        raise ValueError("Invalid relay credentials.")
    # aiortc uses only the first supported TURN URL. Select TLS explicitly.
    return [RTCIceServer(stun), RTCIceServer(urls[-1], username=user, credential=password)]


class DesktopLink:
    def __init__(self, origin, library, account, *, mobile=False):
        self.origin = origin
        self.remote = origin == REMOTE
        self.relay_host = (REMOTE_RELAY if self.remote else _relay_host()) if mobile else None
        self._invite = None
        self.trust = PhoneTrust() if mobile else None
        self.id = secrets.token_hex(16)
        self.library = library
        self.account = account
        self.stopped = Event()
        self.state = "connecting"
        self.ready = Event()

    def start(self, code):
        Thread(target=self._worker, args=(code,), daemon=True).start()
        if not self.ready.wait(10):
            self.stopped.set()
            raise WorkspaceError("Hub did not respond.", "offline", 503)
        if self.state != "online":
            raise WorkspaceError("Could not link this desktop.", self.state, 409)

    def _worker(self, code):
        try:
            from peer_rtc import VideoPeer
            import aiohttp
            asyncio.run(self._run(aiohttp, VideoPeer, code))
        except ImportError:
            self.state = "packages"
        except Exception:
            self.state = "offline"
        finally:
            self.ready.set()
            self.stopped.set()

    async def _run(self, http, peer_class, code):
        base = self.origin + "/v1/personal/"
        headers = {"Origin": self.origin}
        timeout = http.ClientTimeout(total=5)
        claim = {"account": self.account, "code": code}
        if self.relay_host:
            claim["mobile"] = True

        async def reject_redirect(*args):
            raise ValueError("Hub redirects are disabled.")

        trace = http.TraceConfig()
        trace.on_request_redirect.append(reject_redirect)
        async with http.ClientSession(headers=headers, timeout=timeout, trust_env=False,
                                      trace_configs=[trace]) as client:
            async with client.post(base + "claim", json=claim, allow_redirects=False) as response:
                if response.status != 200:
                    self.state = "denied"
                    return
                grant = await response.json()
                credential = grant["credential"]
                if self.remote:
                    assistant_policy.receive(grant.get("studioPolicy"))
            if not isinstance(credential, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{43}", credential):
                raise ValueError("Invalid desktop session.")
            auth = {"Authorization": "Bearer " + credential}
            if self.remote:
                async def invite():
                    async with client.post(base + "invite", json={}, headers=auth, timeout=http.ClientTimeout(total=25),
                                           allow_redirects=False) as response:
                        if response.status != 200 or not 1 <= (response.content_length or 0) <= 1024:
                            raise ValueError("Pairing unavailable.")
                        return await response.json()
                self._invite = (asyncio.get_running_loop(), invite)
            try:
                while not self.stopped.is_set():
                    try:
                        async with client.ws_connect(base + "desktop", headers=auth, heartbeat=15,
                                                     max_msg_size=65536) as ws:
                            self.state = "online"
                            self.ready.set()
                            await self._serve(ws, http, peer_class, client, auth)
                    except http.WSServerHandshakeError:
                        self.state = "revoked"
                        return
                    except (http.ClientError, OSError, TimeoutError):
                        pass
                    if not self.ready.is_set():
                        self.state = "offline"
                        return
                    if not self.stopped.is_set():
                        self.state = "reconnecting"
                        await asyncio.sleep(2)
            finally:
                self._invite = None
                if self.state != "revoked":
                    async with client.post(base + "unlink", json={}, headers=auth, allow_redirects=False):
                        pass

    def issue_phone(self):
        channel = self._invite
        if not self.remote or not channel or self.stopped.is_set() or self.state != "online":
            raise WorkspaceError("Connect this PC first.", "offline", 409)
        try:
            loop, invite = channel
            response = asyncio.run_coroutine_threadsafe(invite(), loop).result(timeout=27)
            if (not isinstance(response, dict) or set(response) != {"ticket", "code", "expiresIn", "mailed"}
                    or not isinstance(response["ticket"], str)
                    or not re.fullmatch(r"[A-Za-z0-9_-]{43}", response["ticket"])
                    or not isinstance(response["code"], str) or not re.fullmatch(r"[0-9]{6}", response["code"])
                    or response["expiresIn"] != 600 or type(response["mailed"]) is not bool
                    or self.stopped.is_set() or self._invite is not channel):
                raise ValueError()
            return dict(url=REMOTE + "/#phone=" + response["ticket"], code=response["code"],
                        expiresIn=600, mailed=response["mailed"])
        except Exception:
            raise WorkspaceError("Phone invitation unavailable.", "invite", 503) from None

    async def _serve(self, ws, http, peer_class, client, auth):
        peer = None
        try:
            while not self.stopped.is_set():
                try:
                    msg = await ws.receive(timeout=.5)
                except asyncio.TimeoutError:
                    continue
                if msg.type != http.WSMsgType.TEXT:
                    break
                event = json.loads(msg.data)
                if peer:
                    await peer.close()
                    peer = None
                if event == {"type": "disconnect"}:
                    continue
                if event.get("type") != "offer" or not isinstance(event.get("sdp"), str):
                    break
                options = {}
                if self.relay_host:
                    try:
                        async with client.post(self.origin + "/v1/personal/ice", json={}, headers=auth,
                                               allow_redirects=False) as response:
                            if response.status != 200 or (response.content_length or 0) > 4096:
                                raise ValueError("Mobile relay unavailable.")
                            options["ice_servers"] = _ice_servers(await response.json(), self.relay_host)
                    except (http.ClientError, OSError, TimeoutError, ValueError):
                        self.state = "relay"
                        self.stopped.set()
                        return
                elif re.search(r"^a=candidate:.*\btyp\s+relay\b", event["sdp"], re.M | re.I):
                    break
                if self.stopped.is_set():
                    break
                if self.trust:
                    options["trust"] = self.trust
                peer = peer_class(self.library, self.stopped, **options)
                try:
                    answer = await asyncio.wait_for(peer.answer(event["sdp"]), 10)
                    await ws.send_json({"type": "answer", "sdp": answer})
                except (ValueError, KeyError, TimeoutError):
                    break
        finally:
            if peer:
                await peer.close()


def _private_projects(workspaces):
    # Optional local operator exclusion list. The network has no setter.
    path = workspaces.root / ".hub-private-projects"
    if not os.path.lexists(path):
        return set()
    try:
        if path.resolve(strict=True) != path.absolute() or not path.is_file() or path.stat().st_size > 65536:
            raise ValueError
        blocked = set(path.read_text(encoding="ascii").splitlines())
        if not blocked or not all(re.fullmatch(r"legacy|[0-9a-f]{32}", uid) for uid in blocked):
            raise ValueError
        return blocked
    except (ValueError, OSError) as exc:
        raise WorkspaceError("Check the local exclusion list.", "denied", 403) from exc


class HubVideos:
    def __init__(self, port=8211):
        self.origin = f"http://127.0.0.1:{port}"
        self.link = None
        self.lock = Lock()
        self.previews = None

    def handle(self, handler, action, body):
        if (handler.project.id != "legacy" or getattr(handler.server, "recovery", False)
                or handler.headers.get_all("Origin", []) != ["http://" + handler.headers["Host"]]
                or handler.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"):
            raise WorkspaceError("Open the desktop library settings in Studio.", "denied", 403)
        if action == "prepare":
            if body.get("confirm") is not True or set(body) != {"confirm"}:
                raise WorkspaceError("Confirm the optional installation.", "denied", 403)
            return peer_setup.prepare()
        if action == "authorize-phone":
            with self.lock:
                target = self.link
                if (set(body) != {"id", "request", "code"} or not target or target.stopped.is_set()
                        or target.id != body["id"] or not target.trust
                        or not target.trust.decide(body["request"], body["code"])):
                    raise WorkspaceError("Restart phone pairing.", "stale", 409)
            return {"ok": True}
        if action == "invite":
            with self.lock:
                target = self.link
                if (not target or not target.remote or body.get("id") != target.id or
                        body.get("confirm") is not True or set(body) != {"id", "confirm"}):
                    raise WorkspaceError("Check the current PC link.", "denied", 403)
            return target.issue_phone()
        workspaces = handler.server.workspaces
        private = _private_projects(workspaces) if action != "disconnect" else set()
        with self.lock:
            if self.previews is None:
                self.previews = PreviewStore(workspaces)
        if action in ("choices", "protect", "restore"):
            project, key = body.get("project"), body.get("key")
            if not isinstance(project, str) or project in private or project not in {p.id for p in workspaces.list()}:
                raise WorkspaceError("Unknown project.", "missing", 404)
            library = PeerLibrary(workspaces, (project,))
            choices = library.list()
            if action == "choices":
                rules, _ = self.previews.rules()
                return dict(items=[dict(key=r["key"], title=r["title"],
                                        preview=(project, r["key"]) in rules) for r in choices])
            if (body.get("confirm") is not True or not isinstance(key, str)
                    or not any(r["key"] == key for r in choices)):
                raise WorkspaceError("Confirm the selected result.", "denied", 403)
            if action == "protect":
                self.previews.protect(library, project, key)
            else:
                self.previews.restore(project, key)
            return {"ok": True}
        with self.lock:
            if action == "connect":
                if self.link and not self.link.stopped.is_set():
                    raise WorkspaceError("Disconnect the current link first.", "linked", 409)
                account, code, ids = body.get("account"), body.get("code"), body.get("projects")
                mobile = body.get("mobile", False)
                remote = body.get("remote", False)
                if type(remote) is not bool or remote and (mobile is not True or account != "owner"):
                    raise WorkspaceError("Check the account and project selection.", "denied", 403)
                tracks, games = body.get("tracks", False), body.get("games", False)
                if (type(tracks) is not bool or type(games) is not bool or (tracks or games) and not mobile
                        or body.get("confirm") is not True or type(mobile) is not bool or not isinstance(ids, list) or not ids
                        or not all(isinstance(uid, str) for uid in ids)
                        or private.intersection(ids) or not set(ids) <= {p.id for p in workspaces.list()}
                        or not isinstance(account, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{2,31}", account)
                        or not isinstance(code, str) or not re.fullmatch(r"[\w-]{32}", code, re.ASCII)):
                    raise WorkspaceError("Check the account and project selection.", "denied")
                library = MediaLibrary(workspaces, tuple(dict.fromkeys(ids)), self.previews,
                                       tracks=tracks, games=games, mobile=mobile)
                link = DesktopLink(REMOTE if remote else self.origin, library, account, mobile=mobile)
                link.start(code)
                self.link = link
            elif action == "ack":
                if not self.link or body.get("id") != self.link.id:
                    raise WorkspaceError("Check the current connection.", "stale", 409)
                if not all(isinstance(body.get(k), str) for k in ("project", "key")):
                    raise WorkspaceError("Unknown request.", "missing", 404)
                self.link.library.acknowledge(body["project"], body["key"])
                return {"ok": True}
            elif action == "disconnect":
                if self.link:
                    if body.get("id") != self.link.id:
                        raise WorkspaceError("Link changed. Check the current connection.", "stale", 409)
                    self.link.stopped.set()
                    self.link = None
            elif action != "status":
                raise WorkspaceError("Unknown desktop action.", "missing", 404)
            link = self.link
            remote = bool(link and link.remote)
            return dict(origin=REMOTE if remote else self.origin, remote=remote, needsPackages=not peer_setup.ready(),
                        trust=link.trust.status() if link and link.trust else None,
                        excluded=sorted(private), id=link.id if link else None, state=link.state if link else "off",
                        mobile=bool(link and link.relay_host),
                        tracks=bool(link and link.library.tracks), games=bool(link and link.library.games),
                        requests=link.library.requests() if link else [],
                        account=link.account if link else "", projects=list(link.library.projects) if link else [])
