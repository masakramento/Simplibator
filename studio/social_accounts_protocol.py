"""Official OAuth and outlet-identity endpoints. This adapter has no content upload operation."""
import base64
import hashlib
import hmac
import json
import re
import time
from urllib import error,parse,request

from project_core import WorkspaceError

YOUTUBE="youtube"
TIKTOK="tiktok"
META=("facebook","instagram")
PROVIDERS=(YOUTUBE,*META,TIKTOK)
GRAPH="https://graph.facebook.com/v26.0"
META_DESKTOP="https://www.facebook.com/connect/login_success.html"
GOOGLE_TOKEN="https://oauth2.googleapis.com/token"
TIKTOK_TOKEN="https://open.tiktokapis.com/v2/oauth/token/"
YOUTUBE_READ="https://www.googleapis.com/auth/youtube.readonly"
YOUTUBE_UPLOAD="https://www.googleapis.com/auth/youtube.upload"
SCOPES={YOUTUBE:[YOUTUBE_READ,YOUTUBE_UPLOAD],TIKTOK:["user.info.basic","video.publish","video.upload"],
        "facebook":["pages_show_list","pages_read_engagement","pages_manage_posts"],
        "instagram":["pages_show_list","pages_read_engagement","instagram_basic","instagram_content_publish"]}


def problem(message,code="social_provider",status=422):
    return WorkspaceError(message,code,status)


def provider_name(value):
    if value not in PROVIDERS:
        raise problem("Choose one of the listed publishing services.")
    return value


def opaque(value,limit=8192):
    if not isinstance(value,str) or not re.fullmatch(r"[!-~]{1,"+str(limit)+r"}",value):
        raise problem("The service credential or identifier is missing or malformed.","social_auth")
    return value


def external_id(value):
    if not isinstance(value,str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,160}",value):
        raise problem("The service did not return a usable outlet identity.","social_identity")
    return value


def label(value):
    if not isinstance(value,str):
        return ""
    return " ".join("".join(c for c in value if c.isprintable()).split())[:160]


def granted(value):
    if isinstance(value,str):
        value=re.split(r"[,\s]+",value.strip())
    if not isinstance(value,list) or len(value)>150:
        raise problem("The service did not verify the granted permissions.","social_permissions",403)
    return sorted(set(i for i in value if isinstance(i,str) and re.fullmatch(r"[\w.:/-]{1,150}",i)))


def modes(provider,scopes):
    scopes=set(scopes)
    if provider==TIKTOK:
        return [mode for name,mode in (("video.publish","direct"),("video.upload","inbox"))
                if "user.info.basic" in scopes and name in scopes]
    required=set(SCOPES[provider])-{"pages_show_list"}
    return ["direct"] if required.issubset(scopes) else []


def unix_expiry(seconds,now):
    if not isinstance(seconds,(int,str)) or isinstance(seconds,bool) or not str(seconds).isdigit():
        raise problem("The provider did not return a valid access-token lifetime.","social_expiry")
    n=int(seconds)
    if not 1<=n<=10*366*86400:
        raise problem("Reconnect this account to obtain a current access token.","social_reconnect",409)
    return now+n


def error_from_service(status,data):
    err=data.get("error") if isinstance(data,dict) else None
    code=err.get("code") if isinstance(err,dict) else err
    credential_errors=("invalid_grant","invalid_token","access_token_invalid","invalid_access_token",190)
    if code in credential_errors or status==401:
        return problem("Authorization expired or was revoked. Reconnect the same outlet.","social_reconnect",409)
    if code in ("invalid_client","unauthorized_client","invalid_client_key"):
        return problem("Check the application ID, secret and registered platform in developer settings.","social_app",422)
    if status==403 or code in ("scope_not_authorized","invalid_scope",10,200):
        return problem("The service denied the required permissions. Check app review, access and account role.","social_permissions",403)
    if status==429 or code in ("rate_limit_exceeded",4,17,32,613):
        return problem("The publishing service rate limit was reached. Retry later.","social_service_busy",503)
    return problem("The service could not complete account verification. Check the developer app settings and try again.","social_provider",502)


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self,*args):
        raise problem("The publishing service returned an unexpected redirect.","social_redirect",502)


class SocialHTTP:
    def __init__(self):
        self.opener=request.build_opener(request.ProxyHandler({}),NoRedirect())

    def json(self,method,url,*,query=None,form=None,bearer=None):
        u=parse.urlsplit(url)
        if (u.scheme!="https" or u.port not in (443,None) or u.username or u.password or u.query or u.fragment
                or u.hostname not in {"oauth2.googleapis.com","www.googleapis.com","graph.facebook.com","open.tiktokapis.com"}):
            raise problem("The publishing identity endpoint is outside this provider.","social_endpoint")
        if query:
            url+="?"+parse.urlencode(query)
        headers={"Accept":"application/json","Accept-Encoding":"identity","User-Agent":"Simplibator-Studio/1"}
        if bearer:
            headers["Authorization"]="Bearer "+opaque(bearer)
        body=None
        if form is not None:
            body=parse.urlencode(form).encode("ascii")
            headers["Content-Type"]="application/x-www-form-urlencoded"
        req=request.Request(url,data=body,method=method,headers=headers)
        try:
            try:
                response=self.opener.open(req,timeout=18)
            except error.HTTPError as exc:
                response=exc
            with response as res:
                payload=res.read(1024*1024+1)
                if len(payload)>1024*1024:
                    raise problem("The service identity response exceeded its limit.","social_provider",502)
                try:
                    obj=json.loads(payload) if payload else {}
                except (ValueError,UnicodeError):
                    obj={}
                    if res.status<400:
                        raise problem("The service returned an unreadable response.","social_provider",502) from None
                if not isinstance(obj,dict):
                    raise problem("The service returned an invalid account response.","social_provider",502)
                issue=obj.get("error")
                if res.status>=400 or (issue and (not isinstance(issue,dict) or issue.get("code") not in ("ok",None))):
                    raise error_from_service(res.status,obj)
                return obj
        except (OSError,error.URLError):
            raise problem("The publishing service could not be reached. Your local connection is preserved.","social_unavailable",503) from None


def authorization_url(provider,app,redirect,state,verifier):
    base={"client_id":app["clientId"],"redirect_uri":redirect,"state":state,"response_type":"code"}
    if provider in META:
        # Meta's documented native desktop flow returns a bearer in the fragment of the registered HTTPS return.
        base.update(response_type="token",scope=",".join(SCOPES[provider]))
        if app.get("configId"):
            base["config_id"]=app["configId"]
        return "https://www.facebook.com/v26.0/dialog/oauth?"+parse.urlencode(base)
    challenge=hashlib.sha256(verifier.encode("ascii")).digest()
    base["code_challenge_method"]="S256"
    if provider==TIKTOK:
        base["client_key"]=base.pop("client_id")
        base.update(code_challenge=challenge.hex(),scope=",".join(["user.info.basic",
                    *[code for mode,code in (("direct","video.publish"),("inbox","video.upload")) if mode in app["tiktokModes"]]]))
        return "https://www.tiktok.com/v2/auth/authorize/?"+parse.urlencode(base)
    base.update(code_challenge=base64.urlsafe_b64encode(challenge).decode("ascii").rstrip("="),
                scope=" ".join(SCOPES[provider]),access_type="offline",prompt="consent select_account")
    return "https://accounts.google.com/o/oauth2/v2/auth?"+parse.urlencode(base)


def token_grant(net,provider,app,fields,old=None,clock=time.time):
    now=int(clock())
    old=old or {}
    auth={"client_key" if provider==TIKTOK else "client_id":app["clientId"]}
    if app.get("clientSecret"):
        auth["client_secret"]=app["clientSecret"]
    obj=net.json("POST",TIKTOK_TOKEN if provider==TIKTOK else GOOGLE_TOKEN,form={**auth,**fields})
    if str(obj.get("token_type","")).lower()!="bearer":
        raise problem("The provider did not issue a bearer token.","social_auth")
    scope=granted(obj["scope"] if "scope" in obj else old.get("scopes"))
    data={"accessToken":opaque(obj.get("access_token")),"scopes":scope,"expiresAt":unix_expiry(obj.get("expires_in"),now)}
    refresh=obj.get("refresh_token") or old.get("refreshToken")
    if refresh:
        data["refreshToken"]=opaque(refresh)
    if obj.get("refresh_expires_in") is not None or obj.get("refresh_token_expires_in") is not None:
        data["refreshExpiresAt"]=unix_expiry(obj.get("refresh_expires_in",obj.get("refresh_token_expires_in")),now)
    elif old.get("refreshExpiresAt"):
        data["refreshExpiresAt"]=old["refreshExpiresAt"]
    if provider==TIKTOK:
        data["subject"]=external_id(obj.get("open_id") or old.get("subject"))
    return data


def identity(net,provider,token):
    auth=token["accessToken"]
    if provider==YOUTUBE:
        q={"mine":"true","part":"snippet","fields":"nextPageToken,items(id,snippet(title,customUrl))","maxResults":2}
        obj=net.json("GET","https://www.googleapis.com/youtube/v3/channels",query=q,bearer=auth)
        items=obj.get("items",[])
        if not isinstance(items,list) or len(items)!=1 or obj.get("nextPageToken"):
            raise problem("Choose a single YouTube or Brand channel in Google's account chooser and reconnect.","social_identity",409)
        row=items[0]
        if not isinstance(row,dict) or not isinstance(row.get("snippet"),dict):
            raise problem("YouTube did not identify the authorized channel.","social_identity",409)
        name=label(row["snippet"].get("title"))
        return {"externalId":external_id(row.get("id")),"displayName":name,"handle":label(row["snippet"].get("customUrl"))}
    if provider==TIKTOK:
        obj=net.json("GET","https://open.tiktokapis.com/v2/user/info/",query={"fields":"open_id,display_name"},bearer=auth)
        data=(obj.get("data") or {}).get("user") or {}
        key=external_id(data.get("open_id"))
        if key!=token.get("subject"):
            raise problem("The TikTok identity differs from the authorized account.","social_identity",409)
        return {"externalId":key,"displayName":label(data.get("display_name")),"handle":""}
    raise problem("Select a supported OAuth identity.")


def meta_proof(app,token):
    return hmac.new(app["clientSecret"].encode(),opaque(token).encode(),hashlib.sha256).hexdigest()


def meta_get(net,app,path,bearer,query):
    return net.json("GET",GRAPH+path,query={**query,"appsecret_proof":meta_proof(app,bearer)},bearer=bearer)


def meta_debug(net,app,access,now):
    body=meta_get(net,app,"/debug_token",app["clientId"]+"|"+app["clientSecret"],{"input_token":opaque(access)})
    data=body.get("data") or {}
    if data.get("is_valid") is not True or str(data.get("app_id"))!=app["clientId"] or data.get("type") not in ("USER","PAGE"):
        raise problem("Use a current Facebook User or Page token created by this developer app.","social_auth",403)
    limits=[data.get(k) for k in ("expires_at","data_access_expires_at")]
    if any(v is not None and (type(v) is not int or v<0) for v in limits):
        raise problem("Meta did not return a valid token expiry.","social_expiry",422)
    until=min((v for v in limits if v),default=None)
    if until and until<=now+15:
        raise problem("This Meta authorization has expired. Reconnect the outlet.","social_reconnect",409)
    return {"type":data["type"],"scopes":granted(data.get("scopes")),"expiresAt":until,
            "subject":str(data.get("profile_id") or ""),"user":str(data.get("user_id") or "")}


def meta_choices(net,provider,app,access,clock=time.time):
    now=int(clock())
    audit=meta_debug(net,app,access,now)
    if audit["type"]=="USER" and audit["expiresAt"] and audit["expiresAt"]<now+36*3600:
        reply=net.json("GET",GRAPH+"/oauth/access_token",query={"grant_type":"fb_exchange_token","client_id":app["clientId"],
                        "client_secret":app["clientSecret"],"fb_exchange_token":access})
        access=opaque(reply.get("access_token"))
        next_audit=meta_debug(net,app,access,now)
        if not audit["user"] or next_audit["type"]!="USER" or next_audit["user"]!=audit["user"]:
            raise problem("The Meta exchange did not preserve the authorized identity.","social_identity",409)
        audit=next_audit
    fields="id,name"
    if provider=="instagram":
        fields+=",instagram_business_account{id,username,name}"
    if audit["type"]=="PAGE":
        page=meta_get(net,app,"/me",access,{"fields":fields})
        if audit["subject"] and page.get("id")!=audit["subject"]:
            raise problem("Meta's Page identity differs from its verified token.","social_identity",409)
        pages=[{**page,"access_token":access}]
    else:
        pages=[]
        after=None
        for batch in range(10):
            q={"fields":fields+",access_token,tasks","limit":50}
            if after:
                q["after"]=after
            data=meta_get(net,app,"/me/accounts",access,q)
            items=data.get("data")
            if not isinstance(items,list) or len(items)>50:
                raise problem("Meta returned an invalid list of Pages.","social_identity",422)
            pages.extend(r for r in items if isinstance(r,dict) and isinstance(r.get("tasks"),list) and
                         set(r["tasks"]).intersection(("MANAGE","CREATE_CONTENT","PROFILE_PLUS_MANAGE","PROFILE_PLUS_CREATE_CONTENT")))
            paging=data.get("paging") or {}
            if not paging.get("next"):
                break
            after=opaque((paging.get("cursors") or {}).get("after"),2048)
        else:
            raise problem("Choose a narrower selection of Pages in Facebook Login for Business.","social_identity",422)
    outlets=[]
    for page in pages:
        page_id=external_id(page.get("id"))
        outlet=page if provider=="facebook" else page.get("instagram_business_account")
        if not isinstance(outlet,dict) or not outlet.get("id") or not page.get("access_token"):
            continue
        record={"externalId":external_id(outlet["id"]),"pageId":page_id,"displayName":label(outlet.get("name") or outlet.get("username")),
                "handle":label(outlet.get("username")),"parentName":label(page.get("name")),"scopes":audit["scopes"],
                "accessToken":opaque(page["access_token"]),"expiresAt":audit["expiresAt"]}
        if any(r["externalId"]==record["externalId"] for r in outlets):
            continue
        outlets.append(record)
    if not outlets:
        raise problem("No eligible Page or linked professional Instagram account was found. Check the app permissions and Page role.",
                      "social_no_outlet",409)
    return outlets


def verify_meta(net,provider,app,record,clock=time.time):
    audit=meta_debug(net,app,record["accessToken"],int(clock()))
    if audit["type"]!="PAGE":
        raise problem("Meta did not issue a Page token for this outlet.","social_identity",409)
    fields="id,name"+(",instagram_business_account{id,username,name}" if provider=="instagram" else "")
    page=meta_get(net,app,"/me",record["accessToken"],{"fields":fields})
    if page.get("id")!=record["pageId"] or (audit["subject"] and audit["subject"]!=record["pageId"]):
        raise problem("The connected Meta Page changed. Reconnect the same outlet.","social_identity",409)
    outlet=page if provider=="facebook" else page.get("instagram_business_account") or {}
    if outlet.get("id")!=record["externalId"]:
        raise problem("The linked professional Instagram account changed. Reconnect the same outlet.","social_identity",409)
    return {**record,"expiresAt":audit["expiresAt"],"scopes":audit["scopes"],"handle":label(outlet.get("username")),
            "displayName":label(outlet.get("name") or outlet.get("username")),"parentName":label(page.get("name"))}
