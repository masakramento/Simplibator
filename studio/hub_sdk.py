"""Optional Simplibator HUB v1 capability reader. Studio remains usable without Hub."""

import json
import re
import urllib.request
from http import HTTPStatus
from http.client import HTTPException


FEATURES = frozenset({
    "identity", "registry", "remoteJobs", "marketplace", "sandboxFinance",
    "payments", "payouts", "farming",
})
DEV_ORIGIN = re.compile(r"http://127\.0\.0\.1:([0-9]{1,5})/?\Z")
MAX_CAPABILITY_BYTES = 8192


class InvalidCapability(ValueError):
    pass


def decode_capabilities(data):
    fields = {"apiVersion", "service", "environment", "features"}
    if (not isinstance(data, dict) or set(data) != fields or type(data.get("apiVersion")) is not int or
            data["apiVersion"] != 1 or data.get("service") != "simplyhub" or
            data.get("environment") != "development"):
        raise InvalidCapability("Unsupported Hub protocol or environment.")
    features = data.get("features")
    if not isinstance(features, dict) or set(features) != FEATURES or any(
        type(value) is not bool for value in features.values()
    ):
        raise InvalidCapability("Invalid capabilities.")
    if features["payments"] or features["payouts"]:
        raise InvalidCapability("Real money is disabled in this release train.")
    return {
        "apiVersion": 1, "service": "simplyhub", "environment": "development",
        "features": features.copy(),
    }


def unique_fields(pairs):
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise InvalidCapability("The response has a duplicate JSON field.")
        fields[key] = value
    return fields


def read_capabilities(response):
    headers = response.headers
    content_types = headers.get_all("Content-Type", [])
    lengths = headers.get_all("Content-Length", [])
    if (response.status != HTTPStatus.OK or headers.defects or len(content_types) != 1
            or headers.get_content_type() != "application/json"
            or headers.get_content_charset() not in (None, "utf-8")
            or headers.get_all("Content-Encoding", []) not in ([], ["identity"])
            or headers.get_all("Transfer-Encoding", []) or len(lengths) != 1
            or not re.fullmatch(r"[0-9]{1,4}", lengths[0])):
        raise InvalidCapability("Unexpected capability representation.")
    length = int(lengths[0])
    if not 1 <= length <= MAX_CAPABILITY_BYTES:
        raise InvalidCapability("The capability response size is outside the limit.")
    body = response.read(length)
    if len(body) != length:
        raise InvalidCapability("The capability response is incomplete.")
    return decode_capabilities(json.loads(body.decode("utf-8"), object_pairs_hook=unique_fields))


class RejectRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise InvalidCapability("The development Hub returned a redirect.")


class HubSDK:
    def __init__(self, dev_origin=None):
        self.dev_origin = dev_origin

    def status(self):
        if self.dev_origin is None or self.dev_origin == "":
            return {"mode": "local-only", "reachable": False, "capabilities": None}
        match = DEV_ORIGIN.fullmatch(self.dev_origin) if isinstance(self.dev_origin, str) else None
        if not match or not 1 <= int(match[1]) <= 65535:
            return {"mode": "invalid-config", "reachable": False, "capabilities": None}
        url = f"http://127.0.0.1:{int(match[1])}/v1/capabilities"
        request = urllib.request.Request(url, headers={"Accept": "application/json"})
        client = urllib.request.build_opener(urllib.request.ProxyHandler({}), RejectRedirects())
        try:
            with client.open(request, timeout=1.5) as response:
                capabilities = read_capabilities(response)
        except (OSError, ValueError, RecursionError, HTTPException):
            return {"mode": "development", "reachable": False, "capabilities": None}
        return {"mode": "development", "reachable": True, "capabilities": capabilities}
