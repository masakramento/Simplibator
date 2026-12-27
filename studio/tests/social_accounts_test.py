"""OAuth contract fixtures plus real Windows DPAPI and a real loopback callback receiver."""
from hashlib import sha256
import base64
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase,main,skipUnless
from unittest.mock import patch
from urllib import error,parse,request

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import social_accounts_routes as routes
from project_core import WorkspaceError
from social_accounts import SocialAccounts
from social_accounts_flow import FlowDesk
from social_accounts_protocol import (GRAPH,SCOPES,GOOGLE_TOKEN,TIKTOK_TOKEN,YOUTUBE_READ,YOUTUBE_UPLOAD,NoRedirect,
                                    SocialHTTP,authorization_url,problem)
from social_accounts_vault import AccountVault,protect_bytes,unprotect_bytes


class ProviderFixture:
    def __init__(self):
        self.calls=[]
        self.channel="UC_fixture_1234"
        self.subject="tt.fixture.1"
        self.tiktok_scopes="user.info.basic,video.upload"
        self.deny_refresh=False
        self.fail_identity=False
        self.meta_scopes=["pages_show_list","pages_read_engagement","pages_manage_posts","instagram_basic","instagram_content_publish"]
        self.ig="4801"
        self.meta_app="4351"
        self.meta_early=False
        self.new_refresh=""
        self.current=1800000000

    def json(self,method,url,*,query=None,form=None,bearer=None):
        self.calls.append((method,url,dict(query or {}),dict(form or {}),bearer))
        if url in (GOOGLE_TOKEN,TIKTOK_TOKEN):
            refresh=form.get("grant_type")=="refresh_token"
            if refresh and self.deny_refresh:raise problem("Reconnect.","social_reconnect",409)
            result={"token_type":"Bearer","access_token":"rotated-access-fixture" if refresh else "first-access-fixture",
                    "refresh_token":self.new_refresh or "refresh-fixture","expires_in":180}
            if url==TIKTOK_TOKEN:
                result.update(open_id=self.subject,scope=self.tiktok_scopes,refresh_expires_in=86400)
            elif not refresh:result["scope"]=" ".join(SCOPES["youtube"])
            return result
        if url.endswith("/youtube/v3/channels"):
            if self.fail_identity:raise problem("Offline.","social_unavailable",503)
            return {"items":[{"id":self.channel,"snippet":{"title":"Fixture channel","customUrl":"@fixture"}}]}
        if url.endswith("/v2/user/info/"):
            return {"data":{"user":{"open_id":self.subject,"display_name":"Fixture creator"}},"error":{"code":"ok"}}
        if url==GRAPH+"/debug_token":
            token=query["input_token"];typ="USER" if "user" in token else "PAGE"
            return {"data":{"app_id":self.meta_app,"is_valid":True,"type":typ,"user_id":"312",
                           "profile_id":"210" if "page-one" in token else "220" if typ=="PAGE" else "",
                           "scopes":self.meta_scopes,"expires_at":self.current+3000 if self.meta_early and token=="meta-user"
                           else self.current+210000 if typ=="USER" else 0,"data_access_expires_at":0}}
        if url==GRAPH+"/oauth/access_token":return {"access_token":"long-meta-user"}
        if url==GRAPH+"/me/accounts":
            return {"data":[{"id":"210","name":"First Page","access_token":"page-one-token","tasks":["CREATE_CONTENT"],
                       "instagram_business_account":{"id":"4701","name":"First Instagram","username":"first_ig"}},
                      {"id":"220","name":"Second Page","access_token":"page-two-token","tasks":["MANAGE"],
                       "instagram_business_account":{"id":"4801","name":"Second Instagram","username":"second_ig"}},
                      {"id":"999","name":"Insights Page","access_token":"no-publish","tasks":["ANALYZE"]}]}
        if url==GRAPH+"/me":
            if bearer=="page-one-token":
                return {"id":"210","name":"First Page","instagram_business_account":{"id":"4701","name":"First Instagram","username":"first_ig"}}
            return {"id":"220","name":"Second Page","instagram_business_account":{"id":self.ig,"name":"Second Instagram","username":"second_ig"}}
        if url.endswith("/revoke") or url.endswith("/oauth/revoke/"):return {}
        raise AssertionError("The account fixture received an unexpected provider route")


@skipUnless(os.name=="nt","Windows per-user DPAPI integration")
class SocialAccountsTests(TestCase):
    def setUp(self):
        temp=TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.clock_value=1800000000;clock=lambda:self.clock_value
        self.net=ProviderFixture();self.desk=FlowDesk(clock);self.a=SocialAccounts("a"*32,self.root,net=self.net,desk=self.desk,clock=clock)
        self.b=SocialAccounts("b"*32,self.root,net=self.net,desk=self.desk,clock=clock)
        self.addCleanup(self.close_all)
    def close_all(self):
        for key,item in list(self.desk.sessions.items()):
            self.desk.cancel(item["scope"],key)
    def configure(self,p="youtube",**extra):
        ids={"youtube":"12345-desktop.apps.googleusercontent.com","tiktok":"desktopkey","instagram":"4351","facebook":"4351"}
        existing=next(a for a in self.a.state()["apps"] if a["provider"]==p)
        return self.a.configure({"provider":p,"expectedRevision":existing["revision"],"clientId":ids[p],"clientSecret":"app-secret-fixture",**extra})
    def local_return(self,uri,values):
        url=uri+("?" if "?" not in uri else "&")+parse.urlencode(values)
        opener=request.build_opener(request.ProxyHandler({}))
        try:res=opener.open(url,timeout=4)
        except error.HTTPError as exc:res=exc
        with res:return res.status,res.read().decode()
    def browser_connect(self,p="youtube"):
        self.configure(p);started=self.a.begin({"provider":p})
        q=dict(parse.parse_qsl(parse.urlsplit(started["authorizationUrl"]).query))
        self.assertEqual(self.local_return(q["redirect_uri"],{"state":"unmatched-fixture-state","code":"fixture"})[0],400)
        before=len(self.net.calls)
        self.assertEqual(self.local_return(q["redirect_uri"],{"state":q["state"],"code":"one-use-fixture"})[0],200)
        self.assertGreater(len(self.net.calls),before)
        item=self.desk.get(self.a.scope,started["flow"]["id"])
        self.assertEqual(item["status"],"choose")
        token_call=next(x for x in reversed(self.net.calls) if x[1] in (GOOGLE_TOKEN,TIKTOK_TOKEN))
        verifier=token_call[3]["code_verifier"].encode()
        hashed=sha256(verifier).digest()
        self.assertEqual(q["code_challenge"],hashed.hex() if p=="tiktok" else base64.urlsafe_b64encode(hashed).decode().rstrip("="))
        self.assertEqual(token_call[3]["redirect_uri"],q["redirect_uri"])
        self.assertEqual(token_call[3]["code"],"one-use-fixture")
        row=self.a.choose({"flowId":item["id"],"choiceId":next(iter(item["choices"]))})["account"]
        return row
    def select_meta(self,p="instagram"):
        self.configure(p)
        start=self.a.from_token({"provider":p,"consent":True,"accessToken":"meta-user"})["flow"]
        self.assertEqual(len(start["choices"]),2)
        row=self.a.choose({"flowId":start["id"],"choiceId":start["choices"][1]["id"]})["account"]
        return row

    def test_dpapi_resists_wrong_purpose_and_the_disk_and_http_stay_secret_free(self):
        data=b"test-only secret"
        out=protect_bytes(data,"qa:a")
        self.assertNotIn(data,out)
        self.assertEqual(unprotect_bytes(out,"qa:a"),data)
        with self.assertRaises(WorkspaceError):unprotect_bytes(out,"qa:b")
        row=self.browser_connect()
        db=self.a.vault.path.read_bytes()
        for key in ("app-secret-fixture","first-access-fixture","refresh-fixture"):
            self.assertNotIn(key.encode(),db)
            self.assertNotIn(key,json.dumps(self.a.state()))
        self.b.vault.path.write_bytes(db)
        with self.assertRaises(WorkspaceError):self.b.state()
        with patch.object(routes,"_service",return_value=self.a):
            public=routes.post_accounts(SimpleNamespace(scope=self.a.scope),"/verify",{"accountId":row["id"],"consent":True})
        self.assertNotIn("accessToken",json.dumps(public))
        self.assertNotIn("refreshToken",json.dumps(public))

    def test_google_target_is_verified_and_scope_changes_are_isolated(self):
        account=self.browser_connect()
        self.assertEqual(account["externalId"],self.net.channel)
        self.assertEqual(self.a.credential(account["id"],"youtube")["accessToken"],"first-access-fixture")
        self.assertFalse(self.b.list())
        with self.assertRaises(WorkspaceError):self.b.credential(account["id"])
        self.net.channel="UC_another"
        with self.assertRaises(WorkspaceError) as e:self.a.credential(account["id"],force_verify=True)
        self.assertEqual(e.exception.code,"social_identity")
        self.assertEqual(self.a.list()[0]["status"],"reconnect")

    def test_tiktok_hex_pkce_and_actual_partial_inbox_scope_renew_with_same_open_id(self):
        self.configure("tiktok",tiktokModes=["inbox"])
        b=self.a.begin({"provider":"tiktok"})
        q=dict(parse.parse_qsl(parse.urlsplit(b["authorizationUrl"]).query))
        self.assertEqual(q["scope"],"user.info.basic,video.upload")
        self.assertTrue(q["redirect_uri"].endswith("/callback/"))
        self.assertEqual(self.local_return(q["redirect_uri"],{"state":q["state"],"code":"fixture"})[0],200)
        flow=self.desk.public(self.desk.get(self.a.scope,b["flow"]["id"]))
        account=self.a.choose({"flowId":flow["id"],"choiceId":flow["choices"][0]["id"]})["account"]
        self.assertEqual(account["capabilities"],["inbox"])
        self.assertNotIn("username",next(c[2]["fields"] for c in self.net.calls if c[1].endswith("/user/info/")))
        self.clock_value+=190;self.net.new_refresh="rotated-refresh-private"
        self.assertEqual(self.a.list()[0]["status"],"refresh-needed")
        got=self.a.credential(account["id"]);self.assertEqual(got["accessToken"],"rotated-access-fixture")
        self.assertEqual(self.a.vault.read()["accounts"][account["id"]]["refreshToken"],"rotated-refresh-private")
        self.assertEqual(self.a.list()[0]["status"],"connected")

    def test_chunk_credentials_reuse_identity_check_but_disconnect_is_immediate(self):
        account=self.browser_connect()
        before=len(self.net.calls)
        for _ in range(30):
            self.assertEqual(self.a.credential(account["id"])["externalId"],self.net.channel)
        self.assertEqual(len(self.net.calls),before)
        self.a.credential(account["id"],force_verify=True)
        self.assertEqual(len(self.net.calls),before+1)
        self.a.disconnect({"accountId":account["id"],"expectedRevision":account["revision"]})
        with self.assertRaises(WorkspaceError):
            self.a.credential(account["id"])
        self.assertEqual(len(self.net.calls),before+1)

    def test_refresh_rotation_persists_if_subsequent_identity_read_is_temporarily_unavailable(self):
        account=self.browser_connect()
        self.clock_value+=190;self.net.fail_identity=True;self.net.new_refresh="rotated-opaque"
        with self.assertRaises(WorkspaceError):self.a.credential(account["id"])
        saved=self.a.vault.read()["accounts"][account["id"]]
        self.assertEqual(saved["refreshToken"],"rotated-opaque")
        self.net.fail_identity=False
        self.assertEqual(self.a.credential(account["id"])["externalId"],account["externalId"])
        self.clock_value+=200;self.net.deny_refresh=True
        with self.assertRaises(WorkspaceError):self.a.credential(account["id"])
        self.assertEqual(self.a.list()[0]["status"],"reconnect")

    def test_meta_chooses_one_page_linked_ig_and_rechecks_actual_page_token(self):
        self.net.meta_early=True
        row=self.select_meta()
        self.assertEqual(row["externalId"],"4801");self.assertEqual(row["pageId"],"220")
        self.assertIn(GRAPH+"/oauth/access_token",[c[1] for c in self.net.calls])
        cred=self.a.credential(row["id"])
        self.assertEqual(cred["accessToken"],"page-two-token")
        self.assertEqual(len(cred["appSecretProof"]),64)
        with patch.object(routes,"_service",return_value=self.a):
            result=routes.post_accounts(self.a.scope,"/verify",{"accountId":row["id"],"consent":True})
        for secret in ("appSecretProof","page-two-token","meta-user","app-secret-fixture"):
            self.assertNotIn(secret,json.dumps(result))
        self.net.ig="changed"
        with self.assertRaises(WorkspaceError):self.a.credential(row["id"],force_verify=True)
        self.assertEqual(self.a.list()[0]["status"],"reconnect")

    def test_meta_masked_return_checks_registered_https_address_and_consumes_only_matching_state(self):
        self.configure("facebook",redirectUri="https://example.org/studio-return")
        result=self.a.begin({"provider":"facebook"})
        opts=dict(parse.parse_qsl(parse.urlsplit(result["authorizationUrl"]).query))
        self.assertEqual(opts["response_type"],"token")
        request={"flowId":result["flow"]["id"]}
        with self.assertRaises(WorkspaceError):self.a.finish({**request,"callbackUrl":"https://elsewhere.example/studio-return#state="+opts["state"]})
        with self.assertRaises(WorkspaceError):self.a.finish({**request,"callbackUrl":opts["redirect_uri"]+"#access_token=meta-user&state=different"})
        self.assertFalse(self.net.calls)
        actual=opts["redirect_uri"]+"#"+parse.urlencode({"state":opts["state"],"access_token":"meta-user"})
        f=self.a.finish({**request,"callbackUrl":actual})["flow"]
        self.assertEqual(len(f["choices"]),2)
        with self.assertRaises(WorkspaceError):self.a.finish({**request,"callbackUrl":actual})
        with self.assertRaises(WorkspaceError):self.b.choose({"flowId":f["id"],"choiceId":f["choices"][0]["id"]})
        self.assertNotIn("meta-user",json.dumps(f));self.assertNotIn("state",f)
        selected=self.a.choose({"flowId":f["id"],"choiceId":f["choices"][0]["id"]})["account"]
        self.assertEqual(selected["externalId"],"210")

    def test_credential_must_match_developer_app_and_permission_reductions_are_visible(self):
        self.configure("facebook");self.net.meta_app="9999"
        with self.assertRaises(WorkspaceError):self.a.from_token({"provider":"facebook","consent":True,"accessToken":"meta-user"})
        self.assertFalse(self.a.list())
        self.net.meta_app="4351";self.net.meta_scopes=["pages_show_list","pages_read_engagement"]
        row=self.select_meta("facebook")
        self.assertEqual(row["status"],"permissions")
        with self.assertRaises(WorkspaceError):self.a.credential(row["id"])
        self.assertEqual(len(self.a.list()),1)

    def test_disconnect_can_be_local_or_revoke_with_separate_confirmation(self):
        row=self.browser_connect("tiktok")
        payload={"accountId":row["id"],"expectedRevision":row["revision"]}
        before=len(self.net.calls)
        with self.assertRaises(WorkspaceError):self.a.disconnect({**payload,"revoke":True})
        self.assertEqual(len(self.net.calls),before)
        self.assertEqual(self.a.disconnect(payload)["remoteRevocation"],"not-requested")
        self.assertFalse(self.a.list());self.assertEqual(len(self.net.calls),before)
        row=self.browser_connect("tiktok")
        self.assertEqual(self.a.disconnect({"accountId":row["id"],"expectedRevision":row["revision"],"revoke":True,
                                            "confirmExternalRevocation":True})["remoteRevocation"],"revoked")
        self.assertTrue(self.net.calls[-1][1].endswith("/oauth/revoke/"))

    def test_registration_rejects_foreign_redirect_invalid_scope_and_stale_edits_before_network(self):
        for provider,uri in (("tiktok","http://example.com:1234/callback/"),("instagram","http://example.com/return")):
            with self.assertRaises(WorkspaceError):self.configure(provider,redirectUri=uri)
        self.configure()
        with self.assertRaises(WorkspaceError):self.a.configure({"provider":"youtube","clientId":"other.apps.googleusercontent.com","expectedRevision":None})
        self.assertFalse(self.net.calls)
        with self.assertRaises(WorkspaceError):SocialHTTP().json("GET","https://example.org/api")
        with self.assertRaises(WorkspaceError):NoRedirect().redirect_request(None,None,302,"",{}, "https://example.org/")
        with self.assertRaises(WorkspaceError):AccountVault("../elsewhere",self.root)
        with self.assertRaises(WorkspaceError):routes.get_accounts(object())

    def test_pending_sessions_expire_and_local_disconnect_invalidates_reconnect(self):
        row=self.select_meta()
        verify=self.a.from_token({"provider":"instagram","consent":True,"accessToken":"meta-user",
             "accountId":row["id"],"expectedRevision":row["revision"]})["flow"]
        self.assertEqual(len(verify["choices"]),1)
        self.a.disconnect({"accountId":row["id"],"expectedRevision":row["revision"]})
        with self.assertRaises(WorkspaceError):self.a.choose({"flowId":verify["id"],"choiceId":verify["choices"][0]["id"]})
        self.clock_value+=602
        self.assertFalse(self.desk.list(self.a.scope))
        with self.assertRaises(WorkspaceError):self.desk.get(self.a.scope,verify["id"])


if __name__=="__main__":
    main()
