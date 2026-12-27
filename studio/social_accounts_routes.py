"""HTTP boundary for project-bound publishing identity. Never returns private credentials."""
from social_accounts import SocialAccounts
from social_accounts_protocol import problem


def _service(context):
    scope=context if isinstance(context,str) else getattr(context,"scope",None) or getattr(context,"id",None)
    return SocialAccounts(scope)


def get_accounts(context,tail=""):
    service=_service(context)
    if tail in ("","/"):
        return service.state()
    if tail.startswith("/flows/"):
        with service.desk.lock:
            return {"flow":service.desk.public(service.desk.get(service.scope,tail.removeprefix("/flows/")))}
    raise problem("Unknown publishing account resource.","social_route",404)


def post_accounts(context,tail,payload):
    if not isinstance(payload,dict):
        raise problem("Send the publishing account parameters.","social_input")
    svc=_service(context)
    if tail=="/configure":
        return svc.configure(payload)
    if tail=="/connect":
        return svc.begin(payload)
    if tail=="/open":
        return svc.open_browser(payload.get("flowId"))
    if tail=="/return":
        return svc.finish(payload)
    if tail=="/token":
        return svc.from_token(payload)
    if tail=="/choose":
        return svc.choose(payload)
    if tail=="/cancel":
        svc.desk.cancel(svc.scope,payload.get("flowId"))
        return {"cancelled":True}
    if tail=="/verify":
        if payload.get("consent") is not True:
            raise problem("Approve identity verification with the selected provider.","social_consent",403)
        key=payload.get("accountId")
        svc.credential(key,force_verify=True)
        return {"account":next(row for row in svc.list() if row["id"]==key)}
    if tail=="/disconnect":
        return svc.disconnect(payload)
    raise problem("Unknown publishing account operation.","social_route",404)
