"""Facebook Page video and Instagram professional Reels via Facebook Login for Business."""

from social_providers_http import (
    GRAPH_VERSION,
    ProviderError,
    bad_reply,
    multipart_file,
    offset,
    remote_id,
    require,
)

GRAPH = "https://graph.facebook.com/" + GRAPH_VERSION + "/"
VIDEO = "https://graph-video.facebook.com/" + GRAPH_VERSION + "/"
RUPLOAD = "https://rupload.facebook.com/ig-api-upload/" + GRAPH_VERSION + "/"


def number(value):
    return remote_id(value, r"[0-9]{1,32}")


def verify(client, provider, account_id):
    fields = "id" if provider == "facebook" else "instagram_business_account"
    row = require(client.request("GET", GRAPH + "me?fields=" + fields), 200).object()
    subject = row if provider == "facebook" else row.get("instagram_business_account")
    if not isinstance(subject, dict) or subject.get("id") != account_id:
        raise ProviderError(
            "account_changed", "The Facebook Page token does not select the approved destination."
        )


def fb_range(ctx, data, sent_end):
    if not isinstance(data, dict):
        raise bad_reply()
    start = offset(data.get("start_offset"), ctx.size)
    end = offset(data.get("end_offset"), ctx.size)
    if start > sent_end:
        raise bad_reply()
    if start == end == ctx.size:
        return "fb_finish", start, end
    if not start < end:
        raise bad_reply()
    return "fb_upload", start, end


def facebook(ctx):
    c, s = ctx.client, ctx.state
    url = VIDEO + ctx.account + "/videos"
    if ctx.phase == "init":
        verify(c, "facebook", ctx.account)
        reply = require(
            c.request("POST", url, form={"upload_phase": "start", "file_size": ctx.size}), 200
        ).object()
        phase, start, end = fb_range(ctx, reply, 0)
        ctx.save(
            phase,
            offset=start,
            end=end,
            sessionId=number(reply.get("upload_session_id")),
            videoId=number(reply.get("video_id")),
        )
        return ctx.pending()
    if ctx.phase == "fb_upload":
        fields = {"upload_phase": "transfer", "upload_session_id": s["sessionId"], "start_offset": s["offset"]}
        headers, body = multipart_file(ctx, fields, s["offset"], s["end"])
        response = c.request("POST", url, headers=headers, body=body)
        if response.status == 400:
            error = response.object().get("error", {})
            # Meta's uploader returns the authoritative offsets when a retried chunk was already received.
            if isinstance(error, dict) and error.get("error_subcode") == 1363037:
                phase, start, end = fb_range(ctx, error.get("error_data") or {}, s["end"])
                ctx.save(phase, offset=start, end=end)
                return ctx.pending(1)
        payload = require(response, 200).object()
        phase, start, end = fb_range(ctx, payload, s["end"])
        ctx.save(phase, offset=start, end=end)
        return ctx.pending()
    if ctx.phase == "fb_finish":
        ctx.save("fb_verify", confirmed=False, polls=0)
        result = c.request(
            "POST",
            url,
            form={
                "upload_phase": "finish",
                "upload_session_id": s["sessionId"],
                "title": ctx.metadata["title"],
                "description": ctx.metadata["description"],
                "published": "true",
            },
        )
        if result.status == 429:
            ctx.save("fb_finish")
        if require(result, 200).object().get("success") is not True:
            raise bad_reply()
        ctx.save("fb_verify", confirmed=True)
        return ctx.pending(10)
    if ctx.phase != "fb_verify":
        raise bad_reply()
    video_id = number(s["videoId"])
    response = c.request("GET", GRAPH + video_id + "?fields=id,status")
    if response.status == 404:
        return ctx.finish("uncertain", receiptId=video_id, reason="video_status_unavailable")
    row = require(response, 200).object()
    if row.get("id") != video_id or not isinstance(row.get("status"), dict):
        raise bad_reply()
    status = row["status"]
    publishing = status.get("publishing_phase", {})
    if status.get("video_status") == "error" or any(
        isinstance(status.get(k), dict) and status[k].get("status") in {"error", "failed"}
        for k in ("processing_phase", "publishing_phase")
    ):
        raise ProviderError("video_rejected", "Facebook could not process or publish this video.")
    if (
        isinstance(publishing, dict)
        and publishing.get("publish_status") == "published"
        or status.get("video_status") == "ready"
        and s.get("confirmed")
    ):
        return ctx.finish("published", remoteId=video_id, actualVisibility="public")
    polls = s.get("polls", 0) + 1
    if not s.get("confirmed") and polls >= 8:
        return ctx.finish("uncertain", receiptId=video_id, reason="finish_unconfirmed")
    ctx.save("fb_verify", polls=polls)
    return ctx.pending(min(900, 30 * (1 + polls // 5)))


def instagram(ctx):
    s, c = ctx.state, ctx.client
    if ctx.phase == "init":
        verify(c, "instagram", ctx.account)
        fields = {
            "media_type": "REELS",
            "upload_type": "resumable",
            "caption": ctx.caption,
            "share_to_feed": str(ctx.metadata["shareToFeed"]).lower(),
        }
        reply = require(c.request("POST", GRAPH + ctx.account + "/media", form=fields), 200, 201).object()
        container = number(reply.get("id"))
        if reply.get("uri", RUPLOAD + container) != RUPLOAD + container:
            raise bad_reply()
        ctx.save("ig_upload", container=container)
        return ctx.pending()
    container = number(s["container"])
    if ctx.phase == "ig_upload":
        ctx.save("ig_recover", polls=0)
        reply = c.request(
            "POST",
            RUPLOAD + container,
            auth="OAuth",
            body=ctx.file(0, ctx.size),
            headers={"offset": "0", "file_size": str(ctx.size), "Content-Type": "application/octet-stream"},
        )
        if reply.status == 429:
            ctx.save("ig_upload")
        if require(reply, 200, 201).object().get("success") is not True:
            raise bad_reply()
        ctx.save("ig_process", polls=0)
        return ctx.pending(60)
    if ctx.phase == "ig_publish":
        ctx.save("ig_verify", polls=0)
        reply = c.request("POST", GRAPH + ctx.account + "/media_publish", form={"creation_id": container})
        if reply.status == 429:
            ctx.save("ig_publish")
        row = require(reply, 200, 201).object()
        return ctx.finish(
            "published", remoteId=number(row.get("id")), receiptId=container, actualVisibility="account"
        )
    if ctx.phase not in {"ig_process", "ig_verify", "ig_recover"}:
        raise bad_reply()
    reply = c.request("GET", GRAPH + container + "?fields=id,status_code")
    if reply.status == 404 and ctx.phase == "ig_verify":
        return ctx.finish("uncertain", receiptId=container, reason="container_status_unavailable")
    row = require(reply, 200).object()
    if row.get("id", container) != container:
        raise bad_reply()
    status = row.get("status_code")
    if status == "PUBLISHED":
        # This is a container receipt. Meta does not return the published media ID from this read.
        return ctx.finish("published", receiptId=container, actualVisibility="account")
    if status in {"ERROR", "EXPIRED"}:
        raise ProviderError("video_rejected", "Instagram rejected this container or its upload expired.")
    if status == "FINISHED" and ctx.phase != "ig_verify":
        ctx.save("ig_publish")
        return ctx.pending()
    if status not in {"IN_PROGRESS", "FINISHED"}:
        raise bad_reply()
    polls = s.get("polls", 0) + 1
    if polls >= 5:
        if ctx.phase == "ig_recover" and not s.get("replaced"):
            # Processing never started after the broken file transfer. No publish call was made for
            # this container. Recreate once: the IG status read does not expose an accepted byte offset.
            ctx.save("init", replaced=True, polls=0)
            return ctx.pending(1, "retry_interrupted_transfer")
        return ctx.finish("uncertain", receiptId=container, reason="container_status_unavailable")
    ctx.save(ctx.phase, polls=polls)
    return ctx.pending(60)
