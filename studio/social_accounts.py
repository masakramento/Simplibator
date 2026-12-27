"""Project-local publishing account connections, explicit outlet selection and refresh."""
from copy import deepcopy
import hashlib
import re
import time
import threading
import webbrowser
from urllib import parse
from uuid import uuid4

from project_core import WorkspaceError
from social_accounts_flow import FlowDesk,checked_return
from social_accounts_protocol import (META,META_DESKTOP,PROVIDERS,SCOPES,TIKTOK,YOUTUBE,SocialHTTP,
                                     authorization_url,identity,meta_choices,meta_proof,modes,opaque,problem,
                                     provider_name,token_grant,verify_meta)
from social_accounts_vault import AccountVault

DESK=FlowDesk()
VERIFIED={}
VERIFIED_LOCK=threading.Lock()
VERIFY_SECONDS=180
TIKTOK_CALLBACK="http://127.0.0.1:*/callback/"
PORTALS={YOUTUBE:"https://console.cloud.google.com/apis/credentials",
         "facebook":"https://developers.facebook.com/apps/","instagram":"https://developers.facebook.com/apps/",
         TIKTOK:"https://developers.tiktok.com/apps/"}
REVOKE_PAGES={YOUTUBE:"https://myaccount.google.com/connections",
              "facebook":"https://www.facebook.com/settings?tab=business_tools",
              "instagram":"https://www.facebook.com/settings?tab=business_tools",
              TIKTOK:"https://support.tiktok.com/en/safety-hc/account-and-user-safety/connect-to-third-party-apps"}


def family(p):
    return "meta" if p in META else p


def app_form(provider,raw,prior):
    cid=raw.get("clientId")
    pattern={YOUTUBE:r"[0-9A-Za-z_-]{4,160}\.apps\.googleusercontent\.com",
             TIKTOK:r"[0-9A-Za-z_-]{3,160}","meta":r"[0-9]{3,32}"}[family(provider)]
    if not isinstance(cid,str) or not re.fullmatch(pattern,cid):
        raise problem("Enter the application ID from this provider's developer console.","social_app")
    previous=prior if prior and cid==prior["clientId"] else {}
    secret=raw.get("clientSecret") or previous.get("clientSecret")
    if secret:
        secret=opaque(secret,512)
    if not secret and provider!=YOUTUBE:
        raise problem("Enter the app secret supplied by your developer account.","social_app")
    app={"clientId":cid,"clientSecret":secret or ""}
    if provider==TIKTOK:
        target=raw.get("redirectUri",previous.get("redirectUri")) or TIKTOK_CALLBACK
        match=re.fullmatch(r"http://(127\.0\.0\.1|localhost):(\*|[0-9]{1,5})(/[A-Za-z0-9_/-]{1,160})",target) if isinstance(target,str) else None
        if not match or (match[2]!="*" and not 1024<=int(match[2])<=65535) or "//" in match[3]:
            raise problem("Use the exact registered TikTok Desktop HTTP loopback callback, with a fixed or wildcard port.","social_callback")
        app["redirectUri"]=target
        modes_selected=raw.get("tiktokModes",previous.get("tiktokModes",["direct","inbox"]))
        if not isinstance(modes_selected,list) or not modes_selected or any(k not in ("direct","inbox") for k in modes_selected):
            raise problem("Choose TikTok Direct Post, inbox upload or both in the developer registration.","social_app")
        app["tiktokModes"]=[k for k in ("direct","inbox") if k in modes_selected]
    if provider in META:
        target=raw.get("redirectUri",previous.get("redirectUri")) or META_DESKTOP
        config=raw.get("configId",previous.get("configId")) or ""
        try:
            url=parse.urlsplit(target)
            if (not isinstance(target,str) or len(target)>512 or not target.isascii() or url.scheme!="https"
                    or not re.fullmatch(r"[A-Za-z0-9.-]+\.[A-Za-z]{2,63}",url.hostname or "") or url.port not in (None,443)
                    or url.username or url.password or url.query or url.fragment or not url.path.startswith("/")
                    or not re.fullmatch(r"/[A-Za-z0-9./_~-]*",url.path) or ".." in url.path.split("/")):
                raise ValueError()
        except (ValueError,TypeError):
            raise problem("Enter the exact registered, trusted HTTPS return URL for Facebook Login.","social_callback") from None
        if not isinstance(config,str) or (config and not re.fullmatch(r"[0-9]{3,32}",config)):
            raise problem("Enter the numeric Facebook Login for Business configuration ID.","social_app")
        app.update(redirectUri=target,configId=config)
    return app


def summary(record,now):
    keys=("id","revision","provider","externalId","displayName","handle","pageId","parentName","scopes","expiresAt",
          "refreshExpiresAt","verifiedAt","capabilities")
    result={k:record.get(k) for k in keys if k in record}
    refresh=bool(record.get("refreshToken") and (not record.get("refreshExpiresAt") or record["refreshExpiresAt"]>now))
    expired=record.get("expiresAt") and record["expiresAt"]<=now
    if record.get("needsReconnect") or (expired and not refresh):
        status="reconnect"
    elif not record.get("capabilities"):
        status="permissions"
    elif expired:
        status="refresh-needed"
    else:
        status="connected"
    return {**result,"status":status,"refreshable":refresh,"renewal":record.get("renewal","reconnect")}


class SocialAccounts:
    def __init__(self,scope,root=None,*,vault=None,net=None,desk=None,clock=time.time):
        self.scope=scope
        self.vault=vault or AccountVault(scope,root)
        self.net=net or SocialHTTP()
        self.desk=desk or DESK
        self.clock=clock

    def list(self):
        return [summary(row,self.clock()) for row in self.vault.read()["accounts"].values()]

    def state(self):
        saved=self.vault.read()
        apps=[]
        for p in PROVIDERS:
            app=saved["apps"].get(family(p)) or {}
            default=TIKTOK_CALLBACK if p==TIKTOK else META_DESKTOP if p in META else "http://127.0.0.1:<port>"
            apps.append({"provider":p,"configured":bool(app),"clientId":app.get("clientId",""),
                         "secretSet":bool(app.get("clientSecret")),"redirectUri":app.get("redirectUri",default),
                         "configId":app.get("configId",""),"tiktokModes":app.get("tiktokModes",["direct","inbox"]),"revision":app.get("revision"),
                         "scopes":SCOPES[p],"developerUrl":PORTALS[p],"revokeUrl":REVOKE_PAGES[p]})
        return {"apps":apps,"accounts":[summary(r,self.clock()) for r in saved["accounts"].values()],
                "flows":self.desk.list(self.scope),"vault":"Windows DPAPI · current user"}

    def configure(self,raw):
        p=provider_name(raw.get("provider"))
        with self.vault.edit() as data:
            prior=data["apps"].get(family(p)) or {}
            if raw.get("expectedRevision")!=prior.get("revision"):
                raise problem("The app registration changed in another window. Reload it first.","social_conflict",409)
            app=app_form(p,raw,prior)
            if any(prior.get(k)!=v for k,v in app.items()):
                data["apps"][family(p)]={**app,"revision":uuid4().hex}
                if prior and prior["clientId"]!=app["clientId"]:
                    for record in data["accounts"].values():
                        if family(record["provider"])==family(p):
                            record["needsReconnect"]=True
        return self.state()

    def _app(self,provider,raw=None):
        app=(raw or self.vault.read())["apps"].get(family(provider))
        if not app:
            raise problem("Save the developer app registration before connecting an outlet.","social_app",409)
        return app

    def begin(self,raw):
        provider=provider_name(raw.get("provider"))
        data=self.vault.read()
        app=self._app(provider,data)
        reconnect=raw.get("accountId")
        if reconnect:
            existing=self._account(data,reconnect,provider)
            if raw.get("expectedRevision")!=existing["revision"]:
                raise problem("Reload the outlet before reconnecting.","social_conflict",409)
        item=self.desk.new(self.scope,provider,app["revision"],reconnect)
        item["accountRevision"]=raw.get("expectedRevision")
        try:
            if provider in META:
                item["redirectUri"]=app["redirectUri"]
            else:
                callback="http://127.0.0.1" if provider==YOUTUBE else app["redirectUri"]
                self.desk.loopback(item,callback,lambda result:self._finish(item["id"],result))
            url=authorization_url(provider,app,item["redirectUri"],item["state"],item["verifier"])
            item["authorizationUrl"]=url
            return {"flow":self.desk.public(item),"authorizationUrl":url}
        except BaseException:
            self.desk.cancel(self.scope,item["id"])
            raise

    def open_browser(self,key):
        with self.desk.lock:
            flow=self.desk.get(self.scope,key)
            if flow["status"]!="waiting" or not flow.get("authorizationUrl"):
                raise problem("Start a pending provider login before opening the browser.","social_flow",409)
            url=flow["authorizationUrl"]
        try:
            opened=webbrowser.open(url,new=2)
        except (OSError,webbrowser.Error):
            opened=False
        return {"opened":bool(opened)}

    def _choices(self,flow,app,rows):
        p=flow["provider"]
        target=flow.get("reconnectId")
        bound=self._account(self.vault.read(),target,p) if target else None
        candidates=[]
        for original in rows:
            row={**original,"provider":p,"appId":app["clientId"],"appRevision":app["revision"]}
            row["scopes"]=[s for s in row["scopes"] if s in SCOPES[p]]
            row["capabilities"]=modes(p,row["scopes"])
            if not bound or row["externalId"]==bound["externalId"]:
                candidates.append(row)
        if not candidates:
            raise problem("Choose the same channel, Page or creator account when reconnecting this outlet.","social_identity",409)
        return self.desk.complete(self.scope,flow["id"],candidates)

    def _finish(self,key,values):
        item=self.desk.claim(self.scope,key,values.get("state"))
        try:
            provider=item["provider"]
            app=self._app(provider)
            if app["revision"]!=item["appVersion"]:
                raise problem("The developer registration changed. Start the account connection again.","social_conflict",409)
            if values.get("error") or values.get("error_reason"):
                raise problem("The account owner cancelled or the provider denied this authorization.","social_denied",403)
            if provider in META:
                rows=meta_choices(self.net,provider,app,opaque(values.get("access_token")),self.clock)
            else:
                fields={"grant_type":"authorization_code","code":opaque(values.get("code"),4096),
                        "redirect_uri":item["redirectUri"],"code_verifier":item["verifier"]}
                grant=token_grant(self.net,provider,app,fields,clock=self.clock)
                rows=[{**grant,**identity(self.net,provider,grant)}]
            self._choices(item,app,rows)
            return True
        except WorkspaceError as exc:
            self.desk.failed(self.scope,key,exc)
            raise
        except Exception:
            exc=problem("The service returned an incomplete identity. Restart the connection.","social_provider",502)
            self.desk.failed(self.scope,key,exc)
            raise exc from None

    def finish(self,raw):
        item=self.desk.get(self.scope,raw.get("flowId"))
        if item["provider"] not in META:
            raise problem("This provider completes authorization through its registered loopback receiver.","social_callback")
        params=checked_return(item["redirectUri"],raw.get("callbackUrl"),True)
        self._finish(item["id"],params)
        return {"flow":self.desk.public(item)}

    def from_token(self,raw):
        p=provider_name(raw.get("provider"))
        if p not in META or raw.get("consent") is not True:
            raise problem("Approve verification of this Meta token with graph.facebook.com.","social_consent",403)
        data=self.vault.read()
        app=self._app(p,data)
        reconnect=raw.get("accountId")
        if reconnect:
            current=self._account(data,reconnect,p)
            if raw.get("expectedRevision")!=current["revision"]:
                raise problem("Reload the outlet before reconnecting.","social_conflict",409)
        item=self.desk.new(self.scope,p,app["revision"],reconnect)
        item["accountRevision"]=raw.get("expectedRevision")
        self.desk.claim(self.scope,item["id"],item["state"])
        try:
            choices=meta_choices(self.net,p,app,opaque(raw.get("accessToken")),self.clock)
            return {"flow":self._choices(item,app,choices)}
        except WorkspaceError as exc:
            self.desk.failed(self.scope,item["id"],exc)
            raise

    def choose(self,raw):
        key=raw.get("flowId")
        # Mark the flow claimed before external verification, without holding other projects' OAuth sessions.
        with self.desk.lock:
            flow=self.desk.get(self.scope,key)
            choice=raw.get("choiceId")
            if flow["status"]!="choose" or not isinstance(choice,str) or choice not in flow["choices"]:
                raise problem("Choose a verified outlet from this connection request.","social_choice",409)
            record=deepcopy(flow["choices"][choice])
            flow["status"]="binding"
        try:
            p=record["provider"]
            app=self._app(p)
            if app["revision"]!=flow["appVersion"]:
                raise problem("The app registration changed during connection. Start again.","social_conflict",409)
            if p in META:
                record=verify_meta(self.net,p,app,record,self.clock)
            record["scopes"]=[s for s in record["scopes"] if s in SCOPES[p]]
            record["capabilities"]=modes(p,record["scopes"])
            with self.desk.lock:
                active=self.desk.get(self.scope,key)
                if active["status"]!="binding":
                    raise problem("The connection was cancelled.","social_flow",409)
                with self.vault.edit() as data:
                    if app["revision"]!=self._app(p,data)["revision"]:
                        raise problem("The developer registration changed. Reconnect the outlet.","social_conflict",409)
                    if flow["reconnectId"]:
                        previous=self._account(data,flow["reconnectId"],p)
                        if previous["revision"]!=flow.get("accountRevision"):
                            raise problem("A newer connection already replaced this outlet. Reload it.","social_conflict",409)
                        if previous["externalId"]!=record["externalId"]:
                            raise problem("This connection selected a different outlet.","social_identity",409)
                    else:
                        previous=next((row for row in data["accounts"].values() if row["provider"]==p
                                       and row["externalId"]==record["externalId"] and row["appId"]==app["clientId"]),{})
                    if len(data["accounts"])>=100 and not previous:
                        raise problem("Remove an unused publishing outlet before adding another.","social_limit",409)
                    rid=previous.get("id") or uuid4().hex
                    if not record.get("refreshToken") and previous.get("refreshToken") and previous["appId"]==app["clientId"]:
                        record["refreshToken"]=previous["refreshToken"]
                        if previous.get("refreshExpiresAt"):
                            record["refreshExpiresAt"]=previous["refreshExpiresAt"]
                    record.update(id=rid,revision=uuid4().hex,verifiedAt=int(self.clock()),
                                  renewal="refresh-token" if record.get("refreshToken") else "reconnect")
                    data["accounts"][rid]=record
                self.desk.cancel(self.scope,key)
            self._remember(app,record)
            return {"account":summary(record,self.clock())}
        except Exception:
            with self.desk.lock:
                current=self.desk.sessions.get(key)
                if current and current["status"]=="binding":
                    current["status"]="choose"
            raise

    @staticmethod
    def _account(data,key,provider=None):
        record=data["accounts"].get(key) if isinstance(key,str) else None
        if not record or (provider is not None and record["provider"]!=provider):
            raise problem("This publishing outlet is outside the selected project or service.","social_account",404)
        return record

    def _cache_key(self,app,rec):
        fingerprint=hashlib.sha256(rec["accessToken"].encode()).hexdigest()
        return (self.scope,rec["id"],rec["revision"],app["revision"],fingerprint)

    def _remember(self,app,rec):
        now=self.clock()
        with VERIFIED_LOCK:
            outdated=[k for k,until in VERIFIED.items() if until<=now]
            for key in outdated:
                del VERIFIED[key]
            if len(VERIFIED)>=2048:
                del VERIFIED[min(VERIFIED,key=VERIFIED.get)]
            VERIFIED[self._cache_key(app,rec)]=now+VERIFY_SECONDS

    def _private(self,app,rec):
        private={"accessToken":rec["accessToken"]}
        if rec["provider"] in META:
            private["appSecretProof"]=meta_proof(app,rec["accessToken"])
        return {**summary(rec,self.clock()),**private}

    def credential(self,key,provider=None,*,force_verify=False):
        """Called after the publisher authorizes provider contact. Public list/state are strictly local reads."""
        data=self.vault.read()
        initial=self._account(data,key,provider)
        app=self._app(initial["provider"],data)
        now=self.clock()
        if (not force_verify and not initial.get("needsReconnect") and initial["capabilities"] and initial["appId"]==app["clientId"]
                and (not initial.get("expiresAt") or initial["expiresAt"]>now+90)):
            with VERIFIED_LOCK:
                if VERIFIED.get(self._cache_key(app,initial),0)>now:
                    return self._private(app,initial)
        failure=None
        with self.vault.edit() as data:
            rec=self._account(data,key,provider)
            p=rec["provider"]
            app=self._app(p,data)
            now=int(self.clock())
            try:
                if app["clientId"]!=rec["appId"] or rec.get("needsReconnect"):
                    raise problem("Reconnect the same outlet using the current developer app.","social_reconnect",409)
                if p in META:
                    if rec.get("expiresAt") and rec["expiresAt"]<=now:
                        raise problem("The Meta grant expired. Verify a new token for the same outlet.","social_reconnect",409)
                    rec.update(verify_meta(self.net,p,app,rec,self.clock))
                else:
                    if rec.get("expiresAt",0)<=now+90:
                        if not rec.get("refreshToken") or (rec.get("refreshExpiresAt") and rec["refreshExpiresAt"]<=now):
                            if rec.get("expiresAt",0)<=now:
                                raise problem("This outlet needs a new login. Use Reconnect.","social_reconnect",409)
                        else:
                            rotated=token_grant(self.net,p,app,{"grant_type":"refresh_token","refresh_token":rec["refreshToken"]},rec,self.clock)
                            # Persist a rotated refresh credential even if a later identity read temporarily fails.
                            rec.update(rotated)
                    current=identity(self.net,p,rec)
                    if current["externalId"]!=rec["externalId"]:
                        raise problem("The service returned another outlet. Reconnect the original account.","social_identity",409)
                    rec.update(current)
                rec["scopes"]=[s for s in rec["scopes"] if s in SCOPES[p]]
                rec["capabilities"]=modes(p,rec["scopes"])
                rec["verifiedAt"]=now
                if not rec["capabilities"]:
                    raise problem("Grant publishing permission for this outlet using Reconnect.","social_permissions",403)
            except WorkspaceError as exc:
                if exc.code in ("social_reconnect","social_identity"):
                    rec["needsReconnect"]=True
                failure=exc
        if failure:
            raise failure
        self._remember(app,rec)
        return self._private(app,rec)

    def disconnect(self,raw):
        revoke=raw.get("revoke") is True
        with self.vault.edit() as data:
            rec=self._account(data,raw.get("accountId"))
            if raw.get("expectedRevision")!=rec["revision"]:
                raise problem("Reload the outlet before disconnecting.","social_conflict",409)
            if revoke and (raw.get("confirmExternalRevocation") is not True or rec["provider"] in META):
                raise problem("Confirm application-wide revocation or remove this project connection locally.","social_consent",403)
            app=self._app(rec["provider"],data)
            del data["accounts"][rec["id"]]
        remote="not-requested"
        if revoke:
            try:
                if rec["provider"]==YOUTUBE:
                    self.net.json("POST","https://oauth2.googleapis.com/revoke",form={"token":rec.get("refreshToken") or rec["accessToken"]})
                else:
                    self.net.json("POST","https://open.tiktokapis.com/v2/oauth/revoke/",form={
                        "client_key":app["clientId"],"client_secret":app["clientSecret"],"token":rec["accessToken"]})
                remote="revoked"
            except WorkspaceError:
                remote="check-provider-settings"
        return {"removed":rec["id"],"remoteRevocation":remote,"revokeUrl":REVOKE_PAGES[rec["provider"]]}
