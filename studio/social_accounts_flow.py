"""One-use, project-bound OAuth sessions and ephemeral loopback receivers."""
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import secrets
import threading
import time
from urllib import parse
from uuid import uuid4

from social_accounts_protocol import problem

TTL=600


def parameters(value):
    try:
        pairs=parse.parse_qsl(value,keep_blank_values=True,strict_parsing=True,max_num_fields=20)
    except (ValueError,UnicodeError):
        raise problem("The authorization return URL is malformed.","social_callback") from None
    if len({k for k,v in pairs})!=len(pairs):
        raise problem("The authorization return contains repeated fields.","social_callback")
    return dict(pairs)


def checked_return(uri,address,fragment):
    if not isinstance(address,str) or len(address)>18000:
        raise problem("Paste the full registered authorization return URL.","social_callback")
    try:
        value=parse.urlsplit(address.strip())
        base=parse.urlunsplit((value.scheme,value.netloc,value.path,"",""))
        if base!=uri or value.username or value.password or (fragment and value.query) or (not fragment and value.fragment):
            raise ValueError()
        return parameters(value.fragment if fragment else value.query)
    except ValueError:
        raise problem("The authorization return does not match the registered callback.","social_callback") from None


class CallbackServer(ThreadingHTTPServer):
    daemon_threads=True
    allow_reuse_address=False

    def get_request(self):
        conn,peer=super().get_request()
        conn.settimeout(4)
        return conn,peer

    def handle_error(self,*args):
        pass


class FlowDesk:
    def __init__(self,clock=time.time):
        self.clock=clock
        self.lock=threading.RLock()
        self.sessions={}

    def _stop(self,item):
        server=item.pop("server",None)
        if server:
            # serve_forever on its own daemon thread, including during an HTTP callback.
            threading.Thread(target=server.shutdown,daemon=True).start()

    def _forget(self,item):
        self._stop(item)
        timer=item.pop("timer",None)
        if timer:
            timer.cancel()

    def _prune(self):
        now=self.clock()
        for key,item in list(self.sessions.items()):
            if item["expiresAt"]<=now:
                self._forget(item)
                del self.sessions[key]

    def new(self,scope,provider,app_version,reconnect):
        with self.lock:
            self._prune()
            previous=[r for r in self.sessions.values() if r["scope"]==scope and r["provider"]==provider]
            for old in previous:
                self._forget(old)
                self.sessions.pop(old["id"],None)
            if len(self.sessions)>=64:
                raise problem("Too many active account connections. Close another connection or retry shortly.","social_busy",409)
            item={"id":uuid4().hex,"scope":scope,"provider":provider,"appVersion":app_version,
                  "reconnectId":reconnect,"expiresAt":int(self.clock())+TTL,"status":"waiting",
                  "state":secrets.token_urlsafe(32),"verifier":secrets.token_urlsafe(64),"choices":{}}
            self.sessions[item["id"]]=item
            timer=threading.Timer(TTL,self._expire)
            timer.daemon=True
            item["timer"]=timer
            timer.start()
            return item

    def get(self,scope,key):
        with self.lock:
            self._prune()
            item=self.sessions.get(key) if isinstance(key,str) else None
            if not item or item["scope"]!=scope:
                raise problem("This connection request expired or belongs to another project. Start again.","social_flow",404)
            return item

    @staticmethod
    def public(item):
        def option(key,o):
            return {"id":key,**{p:o.get(p) for p in ("provider","externalId","displayName","handle","parentName","capabilities")}}
        return {**{k:item.get(k) for k in ("id","provider","reconnectId","expiresAt","status","error","errorCode","redirectUri")},
                "choices":[option(k,r) for k,r in item["choices"].items()]}

    def list(self,scope):
        with self.lock:
            self._prune()
            return [self.public(i) for i in self.sessions.values() if i["scope"]==scope]

    def claim(self,scope,key,state):
        with self.lock:
            item=self.get(scope,key)
            if item["status"]!="waiting" or not isinstance(state,str) or not state.isascii() or not hmac.compare_digest(item["state"],state):
                raise problem("This authorization response does not match the pending request.","social_state",403)
            item["status"]="checking"
            item.pop("state")
            self._stop(item)
            return item

    def complete(self,scope,key,choices):
        with self.lock:
            item=self.get(scope,key)
            if item["status"]!="checking":
                raise problem("This connection is no longer active.","social_flow",409)
            item.update(status="choose",choices={uuid4().hex:c for c in choices})
            item.pop("verifier",None)
            return self.public(item)

    def failed(self,scope,key,exc):
        with self.lock:
            item=self.sessions.get(key)
            if item and item["scope"]==scope and item["status"]=="checking":
                item.update(status="failed",error=str(exc),errorCode=getattr(exc,"code","social_provider"))
                item.pop("verifier",None)

    def cancel(self,scope,key):
        with self.lock:
            item=self.get(scope,key)
            self._forget(item)
            del self.sessions[key]

    def loopback(self,item,template,on_return):
        actual=template.replace(":*","") if ":*" in template else template
        parts=parse.urlsplit(actual)
        port=parts.port or 0
        route=parts.path or "/"
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass

            def do_GET(self):
                accepted=False
                try:
                    if (len(self.path)>16000 or self.client_address[0]!="127.0.0.1" or self.headers.get_all("Host",[])!=[authority]
                            or parse.urlsplit(self.path).path!=route):
                        raise ValueError()
                    query=parse.urlsplit(self.path)
                    if query.netloc or query.scheme or query.fragment:
                        raise ValueError()
                    info=parameters(query.query)
                    accepted=on_return(info)
                except Exception:
                    pass
                note=(b"Authorization received. Return to Studio to choose the verified outlet."
                      if accepted else b"Authorization could not be completed. Return to Studio to check or restart the connection.")
                self.send_response(200 if accepted else 400)
                self.send_header("Content-Type","text/plain; charset=utf-8")
                self.send_header("Content-Length",str(len(note)))
                self.send_header("Cache-Control","no-store")
                self.send_header("Referrer-Policy","no-referrer")
                self.send_header("Content-Security-Policy","default-src 'none'; frame-ancestors 'none'")
                self.end_headers()
                self.wfile.write(note)
        try:
            server=CallbackServer(("127.0.0.1",port),Handler)
        except OSError:
            raise problem("The registered loopback callback port is in use. Close the other connection or change the registered port.","social_callback",409) from None
        authority=f"{parts.hostname}:{server.server_port}"
        redirect="http://"+authority+parts.path
        with self.lock:
            if item["id"] not in self.sessions:
                server.server_close()
                raise problem("The account connection expired.","social_flow",409)
            item.update(server=server,redirectUri=redirect)
        def listen():
            try:
                server.serve_forever(poll_interval=.12)
            finally:
                server.server_close()
        threading.Thread(target=listen,name="studio-account-callback",daemon=True).start()
        return redirect

    def _expire(self):
        with self.lock:
            self._prune()
