"""One durable publishing step. Callers serialize steps per approved target and keep state private."""

import hashlib
import json
import math
import re
from pathlib import Path

import social_providers_meta as meta
import social_providers_tiktok as tiktok
import social_providers_youtube as youtube
from social_providers_http import Client, FileBody, ProviderError, identity, invalid

PROVIDERS = ("youtube", "facebook", "instagram", "tiktok")


def checked_target(provider, account_id):
    if provider not in PROVIDERS:
        raise invalid("Choose a supported social platform.")
    pattern = r"[0-9]{1,32}" if provider in {"facebook", "instagram"} else r"[A-Za-z0-9_.-]{1,128}"
    if not isinstance(account_id, str) or not re.fullmatch(pattern, account_id, re.ASCII):
        raise invalid("Select a verified publishing account.")


def account_policy(provider, account_id, token, *, transport=None, app_secret_proof=None):
    checked_target(provider, account_id)
    client = Client(token, transport, app_secret_proof)
    if provider == "tiktok":
        return tiktok.creator_policy(client, account_id)
    if provider == "youtube":
        youtube.verify(client, account_id)
    else:
        meta.verify(client, provider, account_id)
    return {"provider": provider, "accountId": account_id}


def _text(data, key, limit):
    value = data.get(key, "")
    if (
        not isinstance(value, str)
        or len(value) > limit
        or any(ord(c) < 32 and c not in "\n\r\t" for c in value)
    ):
        raise invalid("A publishing text field exceeds its limit or contains invalid characters.")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise invalid("A publishing text field contains invalid characters.") from None
    return value


def _flag(data, key, default=None):
    value = data.get(key, default)
    if type(value) is not bool:
        raise invalid("Choose each required publishing option explicitly.")
    return value


def validate_metadata(provider, metadata, byte_size, *, preparing_instagram=False):
    """Canonical values used for approval, provider limits, immutable state and the wire payload."""
    if (
        provider not in PROVIDERS
        or not isinstance(metadata, dict)
        or type(byte_size) is not int
        or byte_size <= 0
    ):
        raise invalid("Choose a supported platform and a nonempty MP4.")
    duration = metadata.get("durationSeconds")
    if type(duration) not in (float, int) or not math.isfinite(duration) or duration <= 0:
        raise invalid("The approved video needs a measured duration.")
    title = _text(metadata, "title", 5000)
    description = _text(metadata, "description", 65000)
    visibility = metadata.get("visibility")
    if not isinstance(visibility, str):
        raise invalid("Select this video's visibility.")
    result = {"title": title, "description": description, "durationSeconds": duration, "visibility": visibility}
    caption = "\n\n".join(x for x in (title, description) if x)
    if provider == "youtube":
        if visibility not in {"public", "private", "unlisted"}:
            raise invalid("Choose public, private or unlisted for YouTube.")
        if (
            not title.strip()
            or len(title) > 100
            or len(description.encode("utf-8")) > 5000
            or any(c in title + description for c in "<>")
        ):
            raise invalid(
                "YouTube requires a 1–100-character title and up to 5,000 description bytes without angle brackets."
            )
        if byte_size > 256 * 1024**3 or duration > 12 * 3600:
            raise invalid("YouTube uploads allow up to 256 GB or 12 hours.")
        result.update(
            madeForKids=_flag(metadata, "madeForKids"),
            notifySubscribers=_flag(metadata, "notifySubscribers", False),
        )
        if "aiGenerated" in metadata:
            result["aiGenerated"] = _flag(metadata, "aiGenerated")
    elif provider == "facebook":
        if visibility != "public":
            raise invalid("Facebook Page videos use the Page's public audience.")
        if len(title) > 255:
            raise invalid("The Facebook Page video title exceeds 255 characters.")
    elif provider == "instagram":
        if visibility != "account":
            raise invalid("Instagram Reels inherit the professional account's audience.")
        if (byte_size > 300_000_000 and not preparing_instagram) or not 3 <= duration <= 900:
            raise invalid("Instagram Reels require 3–900 seconds and at most 300 MB.")
        if (
            len(caption) > 2200
            or len(re.findall(r"(?<!\w)#\w+", caption)) > 30
            or len(re.findall(r"(?<!\w)@[\w.]+", caption)) > 20
        ):
            raise invalid("Instagram captions allow 2,200 characters, 30 hashtags and 20 mentions.")
        result["shareToFeed"] = _flag(metadata, "shareToFeed", False)
    else:
        if byte_size > 4_000_000_000:
            raise invalid("This video exceeds TikTok's 4 GB upload limit.")
        options = metadata.get("tiktok")
        if not isinstance(options, dict) or options.get("mode") not in {"direct", "inbox"}:
            raise invalid("Choose TikTok Direct Post or inbox upload.")
        if options.get("consent") is not True:
            raise invalid("TikTok requires the creator's express consent for this video.")
        result["tiktok"] = {"mode": options["mode"], "consent": True}
        if options["mode"] == "inbox":
            if visibility != "inbox" or duration > 600:
                raise invalid(
                    "TikTok inbox uploads allow up to 10 minutes. The creator publishes in the TikTok app."
                )
        else:
            if visibility not in tiktok.PRIVACY or options.get("musicConsent") is not True:
                raise invalid("Choose an available TikTok audience and confirm music usage.")
            if len(caption.encode("utf-16-le")) // 2 > 2200:
                raise invalid("The TikTok caption exceeds 2,200 UTF-16 units.")
            choices = {
                k: _flag(options, k, False)
                for k in (
                    "allowComment",
                    "allowDuet",
                    "allowStitch",
                    "brandOrganic",
                    "brandContent",
                    "brandedConsent",
                )
            }
            if choices["brandContent"] and (
                not choices["brandedConsent"]
                or visibility not in {"PUBLIC_TO_EVERYONE", "MUTUAL_FOLLOW_FRIENDS"}
            ):
                raise invalid(
                    "TikTok paid partnerships require branded-content consent and a public or friends audience."
                )
            result["tiktok"].update(choices, musicConsent=True)
            if "aiGenerated" in metadata:
                result["aiGenerated"] = _flag(metadata, "aiGenerated")
    if provider in {"instagram", "tiktok"}:
        for key in ("width", "height", "fps"):
            if key not in metadata:
                continue
            value = metadata[key]
            if type(value) not in (float, int) or not math.isfinite(value) or value <= 0:
                raise invalid("The approved video's measured dimensions or frame rate are invalid.")
            if key == "fps" and not 23 <= value <= 60:
                raise invalid("This platform requires a measured 23–60 FPS video.")
            if key != "fps" and provider == "tiktok" and not 360 <= value <= 4096:
                raise invalid("TikTok video dimensions must both be between 360 and 4,096 pixels.")
            if key == "width" and provider == "instagram" and value > 1920:
                raise invalid("Instagram Reels allow a maximum width of 1,920 pixels.")
            result[key] = value
    return result


class Context:
    def __init__(self, provider, account_id, client, path, file_identity, metadata, state, checkpoint):
        self.provider, self.account, self.client = provider, account_id, client
        self.path, self.identity, self.size = path, file_identity, file_identity[2]
        self.metadata, self.checkpoint = metadata, checkpoint
        self.caption = "\n\n".join(x for x in (metadata["title"], metadata["description"]) if x)
        scope = hashlib.sha256(
            json.dumps(
                [provider, account_id, str(path), file_identity, metadata],
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        if not isinstance(state, dict) or (
            state and (state.get("version") != 1 or state.get("scope") != scope)
        ):
            raise invalid(
                "This upload checkpoint belongs to a different file, account or approved set of options."
            )
        self.state = dict(state) if state else {"version": 1, "scope": scope, "phase": "init"}

    @property
    def phase(self):
        return self.state["phase"]

    def file(self, start, end):
        if not 0 <= start < end <= self.size:
            raise invalid("The requested upload range is outside the approved file.")
        return FileBody(self.path, self.identity, start, end)

    def save(self, phase, **values):
        updated = {**self.state, **values, "phase": phase}
        self.checkpoint(dict(updated))
        self.state = updated

    def pending(self, delay=0, reason=None):
        result = {"status": "pending", "state": dict(self.state), "retryAfter": delay}
        if reason:
            result["reason"] = reason
        return result

    def finish(self, status, **values):
        if self.phase != "done":
            # Upload session URIs are private capabilities; discard them from terminal receipts.
            terminal = {k: self.state[k] for k in ("version", "scope")}
            terminal.update(phase="done", outcome=status, **{k: v for k, v in values.items() if v is not None})
            self.checkpoint(dict(terminal))
            self.state = terminal
        return {
            "status": self.state["outcome"],
            "state": dict(self.state),
            **{k: v for k, v in self.state.items() if k not in {"version", "scope", "phase", "outcome"}},
        }


def step(
    provider,
    account_id,
    token,
    video_path,
    metadata,
    state,
    checkpoint,
    *,
    transport=None,
    app_secret_proof=None,
):
    checked_target(provider, account_id)
    client = Client(token, transport, app_secret_proof)
    path = Path(video_path)
    if path.is_symlink() or not path.is_file():
        raise invalid("The approved local video is unavailable.")
    path = path.resolve()
    stat = identity(path.stat())
    canonical = validate_metadata(provider, metadata, stat[2])
    ctx = Context(
        provider, account_id, client, path, stat, canonical, {} if state is None else state, checkpoint
    )
    if ctx.phase == "done":
        return ctx.finish(ctx.state["outcome"])
    if not state:
        ctx.save("init")
    initial_phase = ctx.phase
    try:
        if provider == "youtube":
            return youtube.advance(ctx)
        if provider == "tiktok":
            return tiktok.advance(ctx)
        return meta.instagram(ctx) if provider == "instagram" else meta.facebook(ctx)
    except ProviderError as exc:
        # A lost or malformed acknowledgement during these operations must be reconciled before another write.
        probes = {"yt_probe", "fb_verify", "ig_verify", "ig_recover", "tt_probe"}
        if ctx.phase in probes and (exc.retryable or exc.code == "invalid_response"):
            if ctx.phase != initial_phase:
                return ctx.pending(max(5, exc.retry_after), exc.code)
            if exc.code == "invalid_response":
                raise ProviderError(
                    "status_unavailable",
                    "The platform could not confirm the existing upload.",
                    retryable=True,
                    retry_after=30,
                ) from None
        raise
