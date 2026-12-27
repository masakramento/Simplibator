# Personal video protocol v1

The optional pilot is independent of the development capability probe and all publishing and financial APIs. The desktop must be linked by a local user. An account login alone cannot register someone else's desktop.

- Browser POSTs to /v1/personal/login, /state, /pair, /revoke and /logout use same-origin JSON and an HttpOnly session. A single-use pairing code expires in five minutes. POST /v1/personal/claim takes an explicit account and code from the Studio desktop. Its opaque device credential belongs to one account and never reaches the browser.
- A PC connects outbound to /v1/personal/desktop with a bearer credential. A browser connects to /v1/personal/view using its session. The signaling channel carries only JSON offer and answer messages with an SDP string, plus a disconnect event. One connected PC and one active viewer per account in this pilot. Revocation terminates both connections. No media or project metadata in signaling messages.
- The viewer offers a single ordered reliable WebRTC data channel labeled simply-video-v1. ICE gathering completes before SDP exchange. Send JSON text requests with op=list, or op=get with project and key. Project is an explicit Studio project identifier. Key is one immutable catalog key. No filesystem addressing, scripts, uploads or remote desktop commands.
- List returns begin, zero or more item messages with project, projectName, key, title and bytes, then end. Get returns file with project, key, name, bytes and sha256, binary records up to 16384 bytes, then done. Error messages have type=error with a generic code. Allow one operation at a time. The PC validates its local project allowlist and catalog again on every download. A closed signaling socket must close the data channel.
- Local tests use loopback only. Public service requires a separately approved HTTPS/WSS endpoint and authorized ICE policy. The authenticated signaling service is trusted with peer routing and can observe the network metadata in SDP. Never provide an automatic public STUN server, relay or cloud fallback.

## Mobile media extension v1.1

Mobile clients use the same ordered channel. Each item adds category (full, clip, track, game or workflow), kind, media (audio, image or video), created (integer Unix seconds, 0 unknown), access (download or preview) and optional stems (boolean). Preview-only items have an opaque preview key and no source key or original size. The PC validates permissions independently of UI labels. Local-only mode omits protected items.

- The only additional peer operations are preview and stems, each with exactly op, project and key. Preview returns a file envelope with preview=true and the derivative only. Get must reject protected keys and content. A stem request returns requested with the project and key. Neither operation grants new rights.
- The PC opens its data channel with the relay-only policy for mobile links. Each side limits ICE destinations to authorized relay allocations. Only the desktop can prepare a preview, restore original access or extend a media grant. A phone cannot supply workflow content, select a filesystem path or initiate a render.
