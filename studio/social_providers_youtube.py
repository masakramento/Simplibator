"""YouTube Data API v3. Resolve an interrupted PUT against its existing upload session."""

import re
from urllib.parse import urlencode

from social_providers_http import (
    GOOGLE,
    MiB,
    ProviderError,
    bad_reply,
    remote_id,
    require,
    retry_delay,
    validate_url,
)

API = "https://www.googleapis.com/youtube/v3/"
INSERT = "https://www.googleapis.com/upload/youtube/v3/videos"
UPLOAD_PATHS = {"/upload/youtube/v3/videos", "/resumable/upload/youtube/v3/videos"}


def verify(client, account_id, duration=0):
    reply = require(
        client.request(
            "GET", API + "channels?part=id,status&mine=true&fields=items(id,status/longUploadsStatus)"
        ),
        200,
    ).object()
    rows = reply.get("items", [])
    if not isinstance(rows, list):
        raise bad_reply()
    channel = next((item for item in rows if isinstance(item, dict) and item.get("id") == account_id), None)
    if channel is None:
        raise ProviderError("account_changed", "The YouTube token does not select the approved channel.")
    status = channel.get("status", {})
    if not isinstance(status, dict):
        raise bad_reply()
    if duration > 900 and status.get("longUploadsStatus") in {"eligible", "disallowed"}:
        raise ProviderError(
            "long_video_unavailable", "This YouTube channel must enable uploads over 15 minutes."
        )


def uploaded(ctx, reply):
    data = reply.object()
    tag = remote_id(data.get("id"))
    snippet = data.get("snippet", {})
    if not isinstance(snippet, dict) or snippet.get("channelId", ctx.account) != ctx.account:
        return ctx.finish("uncertain", remoteId=tag, reason="account_changed")
    ctx.save("yt_status", videoId=tag, session="", offset=ctx.size)
    return ctx.pending(10)


def advance(ctx):
    c, s, m = ctx.client, ctx.state, ctx.metadata
    if ctx.phase == "init":
        verify(c, ctx.account, m["durationSeconds"])
        query = urlencode(
            {
                "uploadType": "resumable",
                "part": "snippet,status",
                "notifySubscribers": str(m["notifySubscribers"]).lower(),
            }
        )
        status = {"privacyStatus": m["visibility"], "selfDeclaredMadeForKids": m["madeForKids"]}
        if "aiGenerated" in m:
            status["containsSyntheticMedia"] = m["aiGenerated"]
        body = {
            "snippet": {"title": m["title"], "description": m["description"], "categoryId": "1"},
            "status": status,
        }
        reply = require(
            c.request(
                "POST",
                INSERT + "?" + query,
                data=body,
                headers={"X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(ctx.size)},
            ),
            200,
            201,
        )
        session = reply.header("Location")
        validate_url(session, GOOGLE, UPLOAD_PATHS)
        ctx.save("yt_upload", session=session, offset=0)
        return ctx.pending()
    if ctx.phase in {"yt_upload", "yt_probe"}:
        session = s["session"]
        validate_url(session, GOOGLE, UPLOAD_PATHS)
        if ctx.phase == "yt_probe":
            reply = c.request("PUT", session, headers={"Content-Range": f"bytes */{ctx.size}"}, body=b"")
            if reply.status in (404, 410):
                if s.get("possibleFinal"):
                    return ctx.finish("uncertain", reason="final_session_expired")
                raise ProviderError("session_expired", "The unfinished YouTube upload session expired.")
        else:
            start = s["offset"]
            end = min(ctx.size, start + 8 * MiB)
            body = ctx.file(start, end)
            ctx.save("yt_probe", possibleFinal=end == ctx.size, sentEnd=end)
            reply = c.request(
                "PUT",
                session,
                headers={"Content-Type": "video/mp4", "Content-Range": f"bytes {start}-{end - 1}/{ctx.size}"},
                body=body,
            )
        if reply.status in (200, 201):
            if not ctx.state.get("possibleFinal"):
                raise bad_reply()
            return uploaded(ctx, reply)
        require(reply, 308)
        value = reply.header("Range")
        match = re.fullmatch(r"bytes=0-([0-9]{1,18})", value) if value else None
        if value and not match:
            raise bad_reply()
        confirmed = int(match[1]) + 1 if match else 0
        if not 0 <= confirmed < ctx.size or confirmed > ctx.state.get("sentEnd", ctx.size):
            raise bad_reply()
        ctx.save("yt_upload", offset=confirmed, possibleFinal=False)
        return ctx.pending(retry_delay(reply.header("Retry-After")) if reply.header("Retry-After") else 0)
    if ctx.phase != "yt_status":
        raise bad_reply()
    query = urlencode(
        {
            "part": "status,snippet",
            "id": s["videoId"],
            "fields": "items(id,snippet/channelId,status(uploadStatus,privacyStatus))",
        }
    )
    data = require(c.request("GET", API + "videos?" + query), 200).object()
    items = data.get("items", [])
    if not isinstance(items, list):
        raise bad_reply()
    rows = [x for x in items if isinstance(x, dict) and x.get("id") == s["videoId"]]
    if not rows:
        attempts = s.get("missing", 0) + 1
        if attempts >= 8:
            return ctx.finish("uncertain", remoteId=s["videoId"], reason="video_status_unavailable")
        ctx.save("yt_status", missing=attempts)
        return ctx.pending(30)
    row = rows[0]
    snippet, current = row.get("snippet"), row.get("status")
    if not isinstance(snippet, dict) or not isinstance(current, dict):
        raise bad_reply()
    if snippet.get("channelId") != ctx.account:
        return ctx.finish("uncertain", remoteId=s["videoId"], reason="account_changed")
    if current.get("uploadStatus") in {"rejected", "deleted", "failed"}:
        raise ProviderError("video_rejected", "YouTube rejected or removed the uploaded video.")
    if current.get("uploadStatus") == "processed":
        visibility = current.get("privacyStatus")
        if visibility not in {"public", "private", "unlisted"}:
            raise bad_reply()
        return ctx.finish(
            "published",
            remoteId=s["videoId"],
            actualVisibility=visibility,
            reason="visibility_adjusted" if visibility != m["visibility"] else None,
        )
    if current.get("uploadStatus") != "uploaded":
        raise bad_reply()
    polls = s.get("polls", 0) + 1
    ctx.save("yt_status", polls=polls)
    return ctx.pending(min(900, 30 * (1 + polls // 5)))
