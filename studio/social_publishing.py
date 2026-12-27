"""Approval for a selected video, cut revision, destination and post settings."""

from project_core import WorkspaceError, text
from social_queue import PublicationQueue
from social_providers import validate_metadata


def reject(message, code="social_settings"):
    raise WorkspaceError(message, code)


def flag(data, name, default=None):
    value = data.get(name, default)
    if type(value) is not bool:
        reject("Choose an explicit value for " + name + ".")
    return value


def post_settings(common, target, provider, future):
    visibility = target.get("visibility")
    if not isinstance(visibility, str) or len(visibility) > 40:
        reject("Select the visibility for this account.")
    settings = {"title": text(common.get("title"), 100),
                "description": text(common.get("description", ""), 5000, multiline=True),
                "visibility": visibility, "aiGenerated": flag(common, "aiGenerated")}
    if provider == "youtube":
        if visibility not in {"private", "unlisted", "public"}:
            reject("Choose public, unlisted or private for YouTube.")
        settings.update(madeForKids=flag(target, "madeForKids"), notifySubscribers=flag(target, "notifySubscribers", False))
    elif provider == "facebook":
        if visibility != "public":
            reject("Facebook Page videos use the public Page audience.")
    elif provider == "instagram":
        if visibility != "account":
            reject("Choose the Instagram account audience.")
        settings["shareToFeed"] = flag(target, "shareToFeed", True)
    elif provider == "tiktok":
        if future:
            reject("TikTok needs approval for the finished video.", "social_tiktok_ready")
        options = target.get("tiktok")
        if not isinstance(options, dict) or options.get("mode") not in {"direct", "inbox"}:
            reject("Choose TikTok Direct Post or Inbox.")
        direct = options["mode"] == "direct"
        if options.get("consent") is not True or (direct and options.get("musicConsent") is not True):
            reject("Confirm this TikTok upload and its music terms.")
        if not direct and visibility != "inbox":
            reject("The TikTok Inbox audience is chosen in TikTok.")
        if direct and visibility not in {"PUBLIC_TO_EVERYONE","MUTUAL_FOLLOW_FRIENDS","FOLLOWER_OF_CREATOR","SELF_ONLY"}:
            reject("Choose one of the current TikTok account audiences.")
        tt = {"mode": options["mode"], "consent": True}
        for key in ("musicConsent","allowComment","allowDuet","allowStitch","brandOrganic","brandContent","brandedConsent"):
            tt[key] = flag(options, key, False)
        if direct and tt["brandContent"] and (visibility not in {"PUBLIC_TO_EVERYONE","MUTUAL_FOLLOW_FRIENDS"}
                                              or not tt["brandedConsent"]):
            reject("Paid partnerships require a public or friends audience and the branded content terms.")
        settings["tiktok"] = tt
    else:
        reject("Unsupported publication platform.")
    return settings


class Publishing:
    def __init__(self, project, store, videos, accounts, dispatch, policy, inspect=None):
        self.project, self.store, self.videos = project, store, videos
        self.accounts, self.dispatch, self.policy = accounts, dispatch, policy
        self.inspect = inspect
        self.queue = PublicationQueue(store)

    def read(self):
        return {"project": self.project.dto(), "videos": self.videos.catalog(),
                "accounts": self.accounts.list(), "jobs": self.queue.history()}

    def creator_policy(self, account_id):
        cred = self.accounts.credential(account_id, "tiktok")
        return self.policy("tiktok", cred["externalId"], cred["accessToken"])

    def validate(self, body, *, ready_only=False):
        if body.get("confirmed") is not True:
            reject("Confirm the selected destinations before publishing.", "social_consent")
        source = (self.videos.choose(body.get("source"), ready_only=True) if ready_only
                  else self.videos.choose(body.get("source")))
        requested = body.get("targets")
        if not isinstance(requested, list) or not 1 <= len(requested) <= 16:
            reject("Select at least one connected account.")
        known = {a["id"]: a for a in self.accounts.list()}
        targets, seen = [], set()
        media = self.inspect(source) if self.inspect and not source["future"] else None
        for item in requested:
            if not isinstance(item, dict) or not isinstance(item.get("account"), str):
                reject("Select a connected account.", "social_account")
            account = known.get(item["account"])
            if not account or account["id"] in seen:
                reject("Select each account once in this project.", "social_account")
            if account.get("status") in {"reconnect", "permissions"}:
                reject("Reconnect the selected account and grant its posting permission.", "social_account")
            seen.add(account["id"])
            if (item.get("provider"), item.get("externalId")) != (account["provider"], account["externalId"]):
                reject("The destination changed. Reload its account details.", "social_account")
            settings = post_settings(body, item, account["provider"], source["future"])
            if media:
                # Instagram delivery can make a bounded MP4 from a larger source. The worker validates its exact size.
                validate_metadata(account["provider"], settings | {"durationSeconds":media["durationSeconds"]},
                                  source["bytes"], preparing_instagram=account["provider"] == "instagram")
            if account["provider"] == "tiktok" and settings["tiktok"]["mode"] == "direct":
                policy = self.creator_policy(account["id"])
                if settings["visibility"] not in policy["privacyOptions"]:
                    reject("This TikTok account no longer offers the chosen audience.")
                if media and media["durationSeconds"] > policy["maxDurationSeconds"]:
                    reject("The finished video exceeds this TikTok creator's duration limit.")
                for option, restriction in (("allowComment","commentDisabled"),("allowDuet","duetDisabled"),("allowStitch","stitchDisabled")):
                    if settings["tiktok"][option] and policy[restriction]:
                        reject("The selected TikTok interaction is disabled on this account.")
            targets.append((account, settings))
        return source, targets

    def submit(self, body):
        if body.get("telegramReview") is not None and body["telegramReview"] is not False:
            reject("This post needs a Telegram review.", "review_consent")
        source, targets = self.validate(body)
        ids = self.queue.add(source, targets, lambda con: self.videos.latest(con, source["kind"]))
        self.dispatch.watch(self.project.id, self.store)
        return {"ids": ids, "jobs": self.queue.history()}

    def write(self, action, body):
        if action == "/submit":
            return self.submit(body)
        if action == "/policy":
            return self.creator_policy(body.get("account"))
        if action in {"/found","/absent"} and body.get("checkedOnPlatform") is not True:
            reject("Check this account on the platform before resolving an uncertain post.")
        if action in {"/cancel", "/pause", "/retry", "/found", "/absent"}:
            self.queue.change(body.get("id"), action[1:])
            self.dispatch.watch(self.project.id, self.store)
            return {"jobs": self.queue.history()}
        raise WorkspaceError("Publishing action not found.", "social_route", 404)
