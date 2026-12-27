"""TikTok Direct Post and creator inbox, with sequential file chunks and status reconciliation."""

from social_providers_http import (
    MiB,
    TIKTOK_UPLOAD,
    ProviderError,
    bad_reply,
    invalid,
    offset,
    remote_id,
    require,
    validate_url,
)

BASE = "https://open.tiktokapis.com/v2/"
POST = BASE + "post/publish/"
PRIVACY = {"PUBLIC_TO_EVERYONE", "MUTUAL_FOLLOW_FRIENDS", "FOLLOWER_OF_CREATOR", "SELF_ONLY"}
UPLOAD_PATHS = {"/upload/", "/video/"}


def tiktok_data(reply):
    envelope = require(reply, 200).object()
    error = envelope.get("error", {})
    if not isinstance(error, dict) or not isinstance(error.get("code"), str):
        raise bad_reply()
    code = error["code"]
    if code != "ok":
        if code in {"internal_error", "rate_limit_exceeded"}:
            raise ProviderError(
                "platform_busy", "TikTok asked Studio to retry.", retryable=True, retry_after=60
            )
        if code in {
            "spam_risk_too_many_posts",
            "reached_active_user_cap",
            "spam_risk_user_banned_from_posting",
        }:
            raise ProviderError(
                "creator_unavailable", "TikTok reports that this creator cannot publish at this time."
            )
        raise ProviderError("platform_rejected", "TikTok declined the publishing request or its permissions.")
    if not isinstance(envelope.get("data"), dict):
        raise bad_reply()
    return envelope["data"]


def verify(client, account):
    data = tiktok_data(client.request("GET", BASE + "user/info/?fields=open_id"))
    user = data.get("user")
    if not isinstance(user, dict) or user.get("open_id") != account:
        raise ProviderError("account_changed", "The TikTok token does not select the approved creator.")


def creator_policy(client, account):
    verify(client, account)
    raw = tiktok_data(client.request("POST", POST + "creator_info/query/", data={}))
    levels = raw.get("privacy_level_options")
    limit = raw.get("max_video_post_duration_sec")
    if (
        not isinstance(levels, list)
        or any(not isinstance(x, str) for x in levels)
        or type(limit) is not int
        or limit <= 0
    ):
        raise bad_reply()
    result = {
        "provider": "tiktok",
        "accountId": account,
        "privacyOptions": [s for s in levels if s in PRIVACY],
        "maxDurationSeconds": limit,
    }
    for name, field in (("username", "creator_username"), ("nickname", "creator_nickname")):
        value = raw.get(field)
        if not isinstance(value, str) or not value or len(value) > 256 or any(ord(c) < 32 for c in value):
            raise bad_reply()
        result[name] = value
    for name, field in (
        ("commentDisabled", "comment_disabled"),
        ("stitchDisabled", "stitch_disabled"),
        ("duetDisabled", "duet_disabled"),
    ):
        if type(raw.get(field)) is not bool:
            raise bad_reply()
        result[name] = raw[field]
    return result


def validate_policy(metadata, policy):
    options = metadata["tiktok"]
    if metadata["visibility"] not in policy["privacyOptions"]:
        raise invalid("TikTok no longer offers this audience for the selected creator.")
    if metadata["durationSeconds"] > policy["maxDurationSeconds"]:
        raise invalid("This video exceeds the selected creator's TikTok duration limit.")
    if any(
        options[a] and policy[b]
        for a, b in (
            ("allowComment", "commentDisabled"),
            ("allowDuet", "duetDisabled"),
            ("allowStitch", "stitchDisabled"),
        )
    ):
        raise invalid("The creator's current TikTok settings disable a selected interaction.")


def source_info(size):
    # TikTok requires floor division. The final chunk consumes all remaining bytes.
    chunk = size if size < 16 * MiB else 8 * MiB
    count = size // chunk
    if not 1 <= count <= 1000:
        raise invalid("This video exceeds TikTok's chunk count limit.")
    return {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": chunk, "total_chunk_count": count}


def advance(ctx):
    c, s, m = ctx.client, ctx.state, ctx.metadata
    options = m["tiktok"]
    direct = options["mode"] == "direct"
    if ctx.phase == "init":
        source = source_info(ctx.size)
        payload = {"source_info": source}
        if direct:
            validate_policy(m, creator_policy(c, ctx.account))
            post = {
                "title": ctx.caption,
                "privacy_level": m["visibility"],
                "disable_duet": not options["allowDuet"],
                "disable_stitch": not options["allowStitch"],
                "disable_comment": not options["allowComment"],
                "brand_content_toggle": options["brandContent"],
                "brand_organic_toggle": options["brandOrganic"],
            }
            if "aiGenerated" in m:
                post["is_aigc"] = m["aiGenerated"]
            payload["post_info"] = post
        else:
            verify(c, ctx.account)
        url = POST + ("video/init/" if direct else "inbox/video/init/")
        data = tiktok_data(c.request("POST", url, data=payload))
        session = data.get("upload_url")
        validate_url(session, TIKTOK_UPLOAD, UPLOAD_PATHS)
        tracking = remote_id(data.get("publish_id"), r"[A-Za-z0-9_.~-]{1,64}")
        ctx.save("tt_upload", session=session, publishId=tracking, offset=0)
        return ctx.pending()
    if ctx.phase == "tt_upload":
        session = s["session"]
        validate_url(session, TIKTOK_UPLOAD, UPLOAD_PATHS)
        start = s["offset"]
        layout = source_info(ctx.size)
        chunk = layout["chunk_size"]
        end = ctx.size if start // chunk + 1 == layout["total_chunk_count"] else start + chunk
        body = ctx.file(start, end)
        ctx.save("tt_probe", sentEnd=end, polls=0)
        response = c.request(
            "PUT",
            session,
            auth=None,
            body=body,
            headers={"Content-Type": "video/mp4", "Content-Range": f"bytes {start}-{end - 1}/{ctx.size}"},
        )
        if response.status in (403, 404, 416):
            ctx.save("tt_probe", expired=response.status in (403, 404))
            return ctx.pending(5)
        expected = 201 if end == ctx.size else 206
        if 200 <= response.status < 300 and response.status != expected:
            raise bad_reply()
        require(response, expected)
        ctx.save("tt_status" if end == ctx.size else "tt_upload", offset=end, polls=0)
        return ctx.pending(10 if end == ctx.size else 0)
    if ctx.phase not in {"tt_probe", "tt_status"}:
        raise bad_reply()
    tracking = remote_id(s["publishId"], r"[A-Za-z0-9_.~-]{1,64}")
    data = tiktok_data(c.request("POST", POST + "status/fetch/", data={"publish_id": tracking}))
    status = data.get("status")
    if status == "FAILED":
        raise ProviderError("video_rejected", "TikTok could not complete this publishing operation.")
    if status == "PUBLISH_COMPLETE":
        ids = data.get("publicaly_available_post_id", [])
        if not isinstance(ids, list):
            raise bad_reply()
        confirmed = remote_id(ids[0], r"[0-9]{1,32}") if ids else None
        return ctx.finish("published", remoteId=confirmed, receiptId=tracking)
    if status == "SEND_TO_USER_INBOX" and not direct:
        return ctx.finish("submitted", receiptId=tracking, reason="creator_must_finish_in_tiktok")
    if status != "PROCESSING_UPLOAD":
        raise bad_reply()
    if ctx.phase == "tt_status":
        polls = s.get("polls", 0) + 1
        ctx.save("tt_status", polls=polls)
        return ctx.pending(min(300, 15 * (1 + polls // 5)))
    if data.get("uploaded_bytes") is not None:
        received = offset(data["uploaded_bytes"], ctx.size)
        if not s["offset"] <= received <= s["sentEnd"]:
            raise bad_reply()
        if received == ctx.size:
            ctx.save("tt_status", offset=received)
            return ctx.pending(10)
        if s.get("expired"):
            if s["sentEnd"] == ctx.size:
                return ctx.finish("uncertain", receiptId=tracking, reason="final_session_expired")
            raise ProviderError("session_expired", "The TikTok upload session expired before the final chunk.")
        if received % source_info(ctx.size)["chunk_size"] == 0:
            ctx.save("tt_upload", offset=received)
            return ctx.pending(2)
    polls = s.get("polls", 0) + 1
    if polls >= 8:
        return ctx.finish("uncertain", receiptId=tracking, reason="upload_offset_unavailable")
    ctx.save("tt_probe", polls=polls)
    return ctx.pending(10)
