"""Verify the development Hub client fails closed on invalid responses."""

from email.message import Message
from http.client import IncompleteRead
from io import BytesIO
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hub_sdk import (
    FEATURES, MAX_CAPABILITY_BYTES, HubSDK, InvalidCapability, RejectRedirects,
    decode_capabilities, read_capabilities,
)


ORIGIN = "http://127.0.0.1:8200"
UNREACHABLE = {"mode": "development", "reachable": False, "capabilities": None}


def capability():
    return {
        "apiVersion": 1, "service": "simplyhub", "environment": "development",
        "features": {name: False for name in sorted(FEATURES)},
    }


class FixtureResponse(BytesIO):
    def __init__(self, *, body=None, status=200, media_type="application/json; charset=utf-8", fields=()):
        raw = json.dumps(capability()).encode("utf-8") if body is None else body
        super().__init__(raw)
        self.status = status
        self.headers = Message()
        self.headers["Content-Type"] = media_type
        self.headers["Content-Length"] = str(len(raw))
        for key, value in fields:
            self.headers[key] = value


class CapabilityTests(unittest.TestCase):
    def test_reads_canonical_projection(self):
        with FixtureResponse() as response:
            self.assertEqual(read_capabilities(response), capability())

    def test_rejects_an_unsupported_representation(self):
        for options in (
            {"status": 201},
            {"media_type": "text/plain"},
            {"media_type": "application/json; charset=utf-16"},
            {"fields": [("Content-Type", "application/json")]},
            {"fields": [("Content-Length", "0")]},
            {"fields": [("Content-Encoding", "gzip")]},
            {"fields": [("Transfer-Encoding", "chunked")]},
        ):
            with self.subTest(options=options), FixtureResponse(**options) as response:
                with self.assertRaises(InvalidCapability):
                    read_capabilities(response)

    def test_requires_bounded_length_and_complete_body(self):
        for length in (None, "0", str(MAX_CAPABILITY_BYTES + 1), "25600", "not-a-number"):
            with self.subTest(length=length), FixtureResponse() as response:
                del response.headers["Content-Length"]
                if length is not None:
                    response.headers["Content-Length"] = length
                with patch.object(response, "read") as read:
                    with self.assertRaises(InvalidCapability):
                        read_capabilities(response)
                    read.assert_not_called()
        with FixtureResponse(body=b"{}") as response:
            response.headers.replace_header("Content-Length", "3")
            with self.assertRaises(InvalidCapability):
                read_capabilities(response)

    def test_rejects_duplicate_fields(self):
        body = json.dumps(capability()).replace(
            '"service": "simplyhub"', '"service": "simplyhub", "service": "simplyhub"',
        )
        with FixtureResponse(body=body.encode("utf-8")) as response:
            with self.assertRaises(InvalidCapability):
                read_capabilities(response)

    def test_money_flags_and_shape_fail_closed(self):
        for feature in ("payments", "payouts", "identity"):
            with self.subTest(feature=feature):
                dto = capability()
                dto["features"][feature] = 1 if feature == "identity" else True
                with self.assertRaises(InvalidCapability):
                    decode_capabilities(dto)
        with self.assertRaises(InvalidCapability):
            decode_capabilities(capability() | {"apiVersion": True})


class SDKTests(unittest.TestCase):
    def test_disabled_or_invalid_configuration_does_not_open_network(self):
        with patch("hub_sdk.urllib.request.build_opener") as opener:
            for url in (None, ""):
                self.assertEqual(HubSDK(url).status(), UNREACHABLE | {"mode": "local-only"})
            for url in ("https://127.0.0.1:8200", "http://localhost:8200", "http://127.0.0.1:０",
                        "http://127.0.0.1:65536", "http://127.0.0.1:8200/path", 8200):
                with self.subTest(url=url):
                    self.assertEqual(HubSDK(url).status(), UNREACHABLE | {"mode": "invalid-config"})
            opener.assert_not_called()

    def test_transport_errors_and_invalid_payloads_return_unreachable(self):
        with patch("hub_sdk.urllib.request.build_opener") as builder:
            opener = builder.return_value
            opener.open.side_effect = IncompleteRead(b"")
            self.assertEqual(HubSDK(ORIGIN).status(), UNREACHABLE)
            opener.open.side_effect = None
            opener.open.return_value = FixtureResponse(body=b"{}")
            self.assertEqual(HubSDK(ORIGIN).status(), UNREACHABLE)
            request = opener.open.call_args.args[0]
            self.assertEqual(request.full_url, ORIGIN + "/v1/capabilities")
            self.assertEqual(request.get_method(), "GET")
            self.assertEqual(builder.call_args.args[0].proxies, {})
            self.assertIsInstance(builder.call_args.args[1], RejectRedirects)

    def test_redirect_handler_rejects_redirects(self):
        with self.assertRaises(InvalidCapability):
            RejectRedirects().redirect_request(Mock(), Mock(), 302, "Found", Message(), ORIGIN + "/landing")
