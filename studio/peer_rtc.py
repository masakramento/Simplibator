"""Desktop WebRTC answerer for the opt-in v1 private video data channel."""

import asyncio
from collections import deque
from ipaddress import IPv4Address
import json
import socket
import os
import time
from pathlib import Path
import re
import sys

portable = os.environ.get("STUDIO_PORTABLE") == "1"
for package in (("studio-peer-packages",) if portable else ("studio-phone-packages", "studio-peer-packages")):
    path = Path(sys.executable).with_name(package)
    if str(path) not in sys.path and path.is_dir() and path.resolve() == path:
        sys.path.append(str(path))

from peer_trust import fingerprint
from aiortc import RTCConfiguration, RTCIceTransportPolicy, RTCPeerConnection, RTCSessionDescription


def _unique(pairs):
    item = dict(pairs)
    if len(item) != len(pairs):
        raise ValueError("Duplicate field.")
    return item


def relay_sdp(sdp, relay_ip):
    """Check all mobile ICE destinations at the PC, independently of the gateway."""
    if not IPv4Address(relay_ip).is_global:
        raise ValueError("A public relay is required.")
    lines, count = [], 0
    for line in sdp.splitlines():
        if line.startswith("a=candidate:"):
            fields = line.split()
            if (len(fields) < 8 or fields[1] != "1" or fields[2].lower() != "udp"
                    or fields[4] != relay_ip or not fields[5].isdigit()
                    or not 50000 <= int(fields[5]) <= 50127 or fields[6:8] != ["typ", "relay"]):
                raise ValueError("Only relay candidates are allowed.")
            line = " ".join(fields[:8])
            count += 1
        elif line.startswith("o="):
            line = " ".join(line.split()[:3]) + " IN IP4 0.0.0.0"
        elif line.startswith("c="):
            line = "c=IN IP4 " + relay_ip
        elif line.startswith(("a=remote-candidates:", "a=rtcp:")):
            continue
        lines.append(line)
    if not 1 <= count <= 12:
        raise ValueError("No usable relay candidates.")
    return "\r\n".join(lines) + "\r\n"


class VideoPeer:
    def __init__(self, library, stopped, *, ice_servers=(), trust=None):
        self.trust = trust
        self.phone = self.desktop = self.confirmation = None
        self.library = library
        self.stopped = stopped
        self.ice_servers = list(ice_servers)
        policy = RTCIceTransportPolicy.RELAY if self.ice_servers else RTCIceTransportPolicy.ALL
        self.pc = RTCPeerConnection(RTCConfiguration(iceServers=self.ice_servers, iceTransportPolicy=policy))
        self.recent = deque()
        self.transfer_epoch = None
        self.pc.on("datachannel", self.attach)
        self.channel = None
        self.task = None
        self.closed = False

    async def answer(self, sdp):
        if (not isinstance(sdp, str) or len(sdp) > 48000 or len(re.findall(r"^m=", sdp, re.M)) != 1
                or not re.search(r"^m=application [0-9]+ UDP/DTLS/SCTP webrtc-datachannel\r?$", sdp, re.M)):
            raise ValueError("Invalid data offer.")
        if self.ice_servers:
            endpoint = self.ice_servers[-1].urls
            match = re.fullmatch(r"turns:([a-z0-9.-]+):5349\?transport=tcp", endpoint)
            if not match:
                raise ValueError("Invalid relay.")
            relay_ip = await asyncio.to_thread(socket.gethostbyname, match[1])
            sdp = relay_sdp(sdp, relay_ip)
        if self.trust:
            self.phone = fingerprint(sdp)
            if sum(line.lower().startswith("a=fingerprint:") for line in sdp.splitlines()) != 1:
                raise ValueError("Ambiguous phone certificate.")
        await self.pc.setRemoteDescription(RTCSessionDescription(sdp=sdp, type="offer"))
        await self.pc.setLocalDescription(await self.pc.createAnswer())
        answer = self.pc.localDescription.sdp
        if self.trust:
            self.desktop = fingerprint(answer)
        return relay_sdp(answer, relay_ip) if self.ice_servers else answer

    def attach(self, channel):
        if (self.channel or self.closed or channel.label != "simply-video-v1" or not channel.ordered
                or channel.maxRetransmits is not None or channel.maxPacketLifeTime is not None):
            channel.close()
            return
        self.channel = channel

        @channel.on("message")
        def receive(msg):
            if (not isinstance(msg, str) or len(msg) > 1024 or self.closed or self.stopped.is_set()
                    or self.task and not self.task.done()):
                channel.close()
                return
            now = time.monotonic()
            while self.recent and self.recent[0] <= now - 30:
                self.recent.popleft()
            if len(self.recent) >= 30:
                channel.close()
                return
            self.recent.append(now)
            self.task = asyncio.create_task(self.respond(msg))

        @channel.on("close")
        def closed():
            if self.trust:
                self.trust.cancel(self.confirmation)
            if self.task:
                self.task.cancel()

    async def send(self, value):
        while self.channel.bufferedAmount > 512 * 1024:
            if self.closed or self.stopped.is_set() or self.channel.readyState != "open":
                raise ConnectionError
            await asyncio.sleep(.01)
        if self.closed or self.stopped.is_set() or self.channel.readyState != "open":
            raise ConnectionError
        if self.transfer_epoch is not None and self.transfer_epoch != getattr(self.library, "epoch", None):
            raise ValueError("Selection changed.")
        if self.trust and not self.trust.allowed(self.phone):
            raise ConnectionError
        self.channel.send(value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False))

    async def respond(self, msg):
        try:
            request = json.loads(msg, object_pairs_hook=_unique)
            if self.trust and not self.trust.allowed(self.phone):
                if request != {"op": "list"} or not self.phone or not self.desktop:
                    self.channel.close()
                    return
                self.confirmation = self.trust.begin(self.phone, self.desktop)
                if self.confirmation:
                    self.channel.send('{"type":"authorize-device"}')
                    while self.trust.waiting(self.confirmation):
                        if self.closed or self.stopped.is_set() or self.channel.readyState != "open":
                            return
                        await asyncio.sleep(.2)
                    if not self.trust.allowed(self.phone) or self.stopped.is_set() or self.closed:
                        self.channel.close()
                        return
            self.transfer_epoch = getattr(self.library, "epoch", None)
            if request == {"op": "list"}:
                await self.send({"type": "begin"})
                for item in await asyncio.to_thread(self.library.list):
                    await self.send(item)
                await self.send({"type": "end"})
                return
            if (not isinstance(request, dict) or set(request) != {"op", "project", "key"}
                    or request["op"] not in ("get", "preview", "stems")
                    or not isinstance(request["project"], str) or not isinstance(request["key"], str)
                    or not re.fullmatch(r"legacy|[0-9a-f]{32}", request["project"])
                    or not re.fullmatch(r"[a-zA-Z0-9_:-]{1,256}", request["key"])):
                raise ValueError
            project, key = request["project"], request["key"]
            if request["op"] == "stems":
                if self.ice_servers or getattr(self.library, "mobile", False):
                    raise ValueError("The mobile viewer is read-only.")
                await asyncio.to_thread(self.library.request_stems, project, key)
                await self.send(dict(type="requested", project=project, key=key))
                return
            preview = request["op"] == "preview"
            if preview != key.startswith("preview:"):
                raise ValueError("Invalid media operation.")
            resolve = self.library.preview if preview else self.library.video
            video, stream = await asyncio.to_thread(resolve, project, key)
            with stream:
                await self.send(dict(type="file", project=project, key=key, name=video.title,
                                     bytes=video.size, sha256=video.digest, **({"preview": True} if preview else {})))
                while data := await asyncio.to_thread(stream.read, 256 * 1024):
                    for offset in range(0, len(data), 16384):
                        await self.send(data[offset:offset + 16384])
                await self.send({"type": "done"})
        except ConnectionError:
            return
        except Exception:
            if not self.closed and self.channel.readyState == "open" and not self.stopped.is_set():
                self.channel.send('{"type":"error","code":"unavailable"}')

    async def close(self):
        self.closed = True
        if self.trust:
            self.trust.cancel(self.confirmation)
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        await self.pc.close()
