"""Fixed Telegram operations for a privately paired video review."""

from datetime import datetime, timezone
from hashlib import sha256
import http.client
import json
import secrets
from tempfile import TemporaryDirectory
from pathlib import Path

from film_ffmpeg import run
from film_storage import content_hash
from project_core import WorkspaceError
from social_sources import source_file, video_info
from telegram_setup import telegram


LIMIT = 49_000_000


def preview(renderer, store, source):
    """Send the complete source or a complete smaller MP4 for a large video. Never trim."""
    path = source_file(store, source["url"])
    if source["bytes"] <= LIMIT:
        with path.open("rb") as stream:
            data = stream.read(LIMIT + 1)
        if len(data) != source["bytes"] or sha256(data).hexdigest() != source["sha256"]:
            raise WorkspaceError("The selected video changed.", "social_digest", 409)
        return data, path.suffix.lower(), False
    info, _ = video_info(renderer, path)
    seconds = info["durationSeconds"]
    rate = min(2800, int(43_000_000 * 8 / 1000 / seconds) - 96)
    error = WorkspaceError("This video cannot fit a complete Telegram preview.", "review_size")
    if rate < 160:
        raise error
    with TemporaryDirectory(prefix="studio-review-") as directory:
        folder = Path(directory)
        out = folder / "preview.mp4"
        run([renderer.encoder, "-nostdin", "-loglevel", "error", *renderer.input_options(path), "-i", path,
             "-map", "0:V:0", "-map", "0:a:0?", "-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1",
             "-vf", "scale=w='min(iw,960)':h='min(ih,960)':force_original_aspect_ratio=decrease:force_divisible_by=2",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast", "-b:v", f"{rate}k",
             "-maxrate", f"{rate}k", "-bufsize", f"{rate*2}k", "-c:a", "aac", "-b:a", "80k", "-ac", "2",
             "-movflags", "+faststart", out], folder, 480, "Cannot prepare the Telegram preview.")
        converted, _ = video_info(renderer, out)
        if (abs(converted["durationSeconds"] - seconds) > 0.25 or not 0 < out.stat().st_size <= LIMIT
                or content_hash(path) != source["sha256"]):
            raise error
        return out.read_bytes(), ".mp4", True


def send_document(binding, data, extension, caption):
    if extension not in {".mp4", ".webm"} or not 0 < len(data) <= LIMIT:
        raise ValueError
    boundary = secrets.token_hex(24)
    prefix = ""
    for key, value in (("chat_id", binding["chat"]), ("protect_content", "true"), ("caption", caption)):
        prefix += f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'
    prefix += (f'--{boundary}\r\nContent-Disposition: form-data; name="document"; filename="review{extension}"\r\n'
               f'Content-Type: video/{extension[1:]}\r\n\r\n')
    body = b"".join([prefix.encode("utf8"), data, f"\r\n--{boundary}--\r\n".encode()])
    client = http.client.HTTPSConnection("api.telegram.org", timeout=90)
    try:
        client.request("POST", "/bot" + binding["token"] + "/sendDocument", body,
                       {"Content-Type": "multipart/form-data; boundary=" + boundary})
        reply = client.getresponse()
        raw = reply.read(1024**2 + 1)
        if reply.status != 200 or len(raw) > 1024**2:
            raise ValueError
        value = json.loads(raw)
        document = value["result"]["document"]
        if value["ok"] is not True or not document.get("file_id") or document.get("file_size") != len(data):
            raise ValueError
        return value["result"]
    finally:
        client.close()


def receipt(binding, sent):
    if (sent["chat"]["type"] != "private" or sent["chat"]["id"] != binding["chat"]
            or sent["from"]["id"] != binding["bot"] or sent["from"]["is_bot"] is not True
            or type(sent["message_id"]) is not int or sent["message_id"] <= 0):
        raise ValueError
    return sent["message_id"]


def prompt(payload, expires, proxy):
    uk = payload["language"] == "uk"
    def t(en, ua):
        return ua if uk else en

    names = {
        "madeForKids": t("For kids", "Для дітей"), "notifySubscribers": t("Notify", "Сповістити підписників"),
        "shareToFeed": t("Feed", "Стрічка"), "allowComment": t("Comments", "Коментарі"),
        "allowDuet": t("Duet", "Дует"), "allowStitch": t("Stitch", "Зшивання"),
        "brandOrganic": t("Own brand", "Власний бренд"), "brandContent": t("Paid partnership", "Партнерство"),
        "musicConsent": t("Music terms", "Умови музики"), "brandedConsent": t("Brand terms", "Умови реклами"),
    }
    destination = {"youtube": "YouTube", "instagram": "Instagram Reels", "facebook": "Facebook Page", "tiktok": "TikTok"}
    lines = [t("Approve this video for all destinations?", "Погодити це відео для всіх вибраних акаунтів?")]
    lines.append(t("Project · ", "Проєкт · ") + payload["projectName"] + " · " + payload["projectId"][:8])
    if proxy:
        lines.append(t("Smaller preview. Studio will use the original.", "Зменшене прев’ю. Studio використає оригінал."))
    stamp = datetime.fromtimestamp(expires, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines.append(t("Valid until ", "Дійсне до ") + stamp)
    for target in payload["targets"]:
        lines += ["", f'{destination[target["provider"]]} · {target["display"]} · {target["externalId"]}',
                  t("Audience · ", "Аудиторія · ") + target["visibility"]]
        tt = target.get("tiktok", {})
        if tt.get("mode") == "inbox":
            lines.append(t("Draft only. Finish posting in TikTok.", "Лише чернетка. Завершіть публікацію в TikTok."))
        else:
            options = target | tt
            lines.append(" · ".join(f"{label} {'✓' if options[k] else '✗'}"
                                    for k, label in names.items() if k in options))
    lines += ["", t("AI disclosure", "Позначка ШІ") + (" ✓" if payload["aiGenerated"] else " ✗"),
              t("Post text", "Текст допису"), payload["title"], "", payload["description"]]
    result = "\n".join(lines).strip()
    if len(result.encode("utf-16-le")) > 2 * 4096:
        raise WorkspaceError("Shorten the caption or reduce destinations to fit one review.", "review_length")
    return result


def send_buttons(binding, media, message, yes, no, lang):
    labels = ("Погодити", "Відхилити") if lang == "uk" else ("Approve", "Reject")
    sent = telegram(binding["token"], "sendMessage", {
        "chat_id": binding["chat"], "text": message, "protect_content": True,
        "reply_parameters": {"message_id": media, "allow_sending_without_reply": False},
        "link_preview_options": {"is_disabled": True},
        "reply_markup": {"inline_keyboard": [[{"text": label, "callback_data": value}
                                              for label, value in zip(labels, (yes, no))]]}})
    if sent.get("reply_to_message", {}).get("message_id") != media:
        raise ValueError
    return receipt(binding, sent)
