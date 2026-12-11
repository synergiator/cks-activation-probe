import argparse
from contextlib import redirect_stdout, redirect_stderr
from datetime import datetime, timezone
from http.client import IncompleteRead
from io import BytesIO, StringIO
import json
import os
import unittest
from unittest.mock import MagicMock, Mock, call, patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs

import probe

PROJECT = "12345678-1234-1234-1234-123456789abc"
LAB = "https://cloudstack.lab.example/client/api"
VM_OK = (200, {"listvirtualmachinesresponse": {}})
CKS_OK = (200, {"listkubernetesclustersresponse": {}})
DISCOVERY_EMPTY = (200, {"listapisresponse": {}})
REFUSAL = "The given command 'listKubernetesClusters' either does not exist, is not available for user."


def error(code, text, envelope="listkubernetesclustersresponse"):
    return code, {envelope: {"errorcode": code, "errortext": text}}


class ClassificationTests(unittest.TestCase):
    def test_empty_and_paginated_lists_are_allowed(self):
        for payload in ({}, {"count": 0}, {"count": 0, "kubernetescluster": []},
                        {"count": 4, "kubernetescluster": [{"name": "synthetic"}]}):
            with self.subTest(payload=payload):
                self.assertEqual(probe.classify(200, {"listkubernetesclustersresponse": payload}), "allowed")

    def test_explicit_messages(self):
        for code, message, expected in (
            (401, REFUSAL, "denied"),
            (531, "The API listKubernetesClusters is denied for the user's/account's project role.", "denied"),
            (530, "Kubernetes Service plugin is disabled", "disabled"),
        ):
            with self.subTest(code=code):
                self.assertEqual(probe.classify(*error(code, message)), expected)

    def test_ambiguous_replies_stay_inconclusive(self):
        for reply in (
            error(401, "unable to verify user credentials and/or request signature"),
            error(403, "Forbidden", "errorresponse"),
            error(432, "API not available", "errorresponse"),
            error(429, "Rate limited"), error(530, "Internal failure"),
            (502, error(401, REFUSAL)[1]), (200, error(401, REFUSAL)[1]),
            (200, {"listkubernetesclustersresponse": {"other": []}}),
            (200, {"listkubernetesclustersresponse": {"count": True}}),
            (200, {"listkubernetesclustersresponse": {"count": 2, "kubernetescluster": ["not an object"]}}),
            (200, {"listkubernetesclustersresponse": {"count": 0, "kubernetescluster": [{}]}}),
            (200, {"loginresponse": {}}), (200, {}), (200, None),
            (200, {**CKS_OK[1], "errorresponse": {}}),
            (401, {"listkubernetesclustersresponse": {"errorcode": 401, "errortext": REFUSAL, "count": 0}}),
        ):
            with self.subTest(reply=reply):
                self.assertEqual(probe.classify(*reply), "inconclusive")

    def test_discovery_can_contain_other_api_names(self):
        for names, expected in [(["listZones", probe.CKS], "listed"),
                                (["listZones"], "not_listed"), ([None], "unknown")]:
            data = {"listapisresponse": {"count": len(names), "api": [{"name": n} for n in names]}}
            self.assertEqual(probe.discovery_hint(200, data), expected)


class ScopeTests(unittest.TestCase):
    def test_baseline_failure_stops_all_further_requests(self):
        client = Mock()
        client.post.return_value = error(401, "expired signature")
        self.assertEqual(probe.check(client, None), {
            "baseline": "failed", "observed": "inconclusive", "discovery": "not_checked",
        })
        client.post.assert_called_once_with(probe.BASELINE, {"page": "1", "pagesize": "1", "listall": "false"})

    def test_project_is_used_for_both_calls_but_not_discovery(self):
        client = Mock()
        client.post.side_effect = [VM_OK, CKS_OK]
        params = {"page": "1", "pagesize": "1", "listall": "false", "projectid": PROJECT}
        self.assertEqual(probe.check(client, PROJECT), {
            "baseline": "ok", "observed": "allowed", "discovery": "not_checked",
        })
        self.assertEqual(client.post.call_args_list, [call(probe.BASELINE, params), call(probe.CKS, params)])

    def test_discovery_does_not_override_either_outcome(self):
        client = Mock()
        client.post.side_effect = [VM_OK, CKS_OK, DISCOVERY_EMPTY]
        self.assertEqual(probe.check(client, None)["observed"], "allowed")
        client.post.side_effect = [VM_OK, error(401, REFUSAL), (200, {
            "listapisresponse": {"count": 1, "api": [{"name": probe.CKS}]},
        })]
        self.assertEqual(probe.check(client, None), {"baseline": "ok", "observed": "denied", "discovery": "listed"})
        client.post.assert_called_with(probe.DISCOVERY, {"name": probe.CKS})


class TransportTests(unittest.TestCase):
    def test_signing_matches_independent_openssl_vector(self):
        now = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
        body = probe.signed_form(probe.CKS, {"page": "1", "pagesize": "1", "listall": "false",
                                  "projectid": PROJECT}, "lab+key=", "dummy_secret", now)
        fields = parse_qs(body.decode("ascii"))
        self.assertEqual(fields["signature"], ["NBVvpZYChUzq56Cx8lDoZGCLxFE="])
        self.assertEqual(fields["apikey"], ["lab+key="])
        self.assertEqual(fields["expires"], ["2026-01-02T03:09:05Z"])
        self.assertNotIn(b"dummy_secret", body)

    def test_post_keeps_credentials_out_of_url_and_disables_proxy_and_redirect(self):
        with patch.object(probe, "build_opener") as factory:
            http = factory.return_value
            client = probe.LabClient(LAB, "dummy_key", "dummy_secret")
            proxy, redirect = factory.call_args.args
            self.assertEqual(proxy.proxies, {})
            self.assertIsNone(redirect.redirect_request(None, None, 302, None, None, "https://other.example/"))
            response = http.open.return_value.__enter__.return_value
            response.getcode.return_value = 200
            response.read.return_value = b'{"listkubernetesclustersresponse":{}}'
            self.assertEqual(client.post(probe.CKS, {}), CKS_OK)
            request = http.open.call_args.args[0]
            self.assertEqual(request.full_url, LAB)
            self.assertEqual(request.get_method(), "POST")
            self.assertEqual(http.open.call_args.kwargs["timeout"], 10)
            response.read.assert_called_once_with(probe.MAX_BODY + 1)
            self.assertNotIn(b"dummy_secret", request.data)

    def test_known_http_error_body_is_retained_but_unusable_bodies_are_not(self):
        client = probe.LabClient(LAB, "dummy_key", "dummy_secret")
        client.opener = Mock()
        client.opener.open.return_value = MagicMock()
        fault = error(401, REFUSAL)
        body = BytesIO(json.dumps(fault[1]).encode())
        client.opener.open.side_effect = HTTPError(LAB, 401, "Unauthorized", {}, body)
        self.assertEqual(client.post(probe.CKS, {}), fault)
        self.assertTrue(body.closed)
        for exception in (URLError("offline"), IncompleteRead(b"partial")):
            client.opener.open.side_effect = exception
            self.assertEqual(client.post(probe.CKS, {}), (None, None))
        client.opener.open.side_effect = None
        response = client.opener.open.return_value.__enter__.return_value
        response.getcode.return_value = 200
        for raw in (b"x" * (probe.MAX_BODY + 1), b'{"k":1,"k":2}', b"<html>"):
            response.read.return_value = raw
            self.assertIsNone(client.post(probe.CKS, {})[1])

    def test_command_outside_allowlist_never_reaches_transport(self):
        client = probe.LabClient(LAB, "dummy_key", "dummy_secret")
        client.opener = Mock()
        with self.assertRaisesRegex(ValueError, "unsupported probe command"):
            client.post("unrecognizedCommand", {})
        client.opener.open.assert_not_called()


class CliTests(unittest.TestCase):
    def test_endpoint_and_project_validation(self):
        self.assertEqual(probe.lab_endpoint(LAB), LAB)
        for endpoint in (LAB.replace("https:", "http:"), LAB + "?x=y", LAB + "#", LAB + "\t",
                         "https://user@cloudstack.lab.example/client/api", "https://example:0/client/api",
                         "https://example:99999/client/api", "https://example/wrong/api"):
            with self.assertRaises(argparse.ArgumentTypeError):
                probe.lab_endpoint(endpoint)
        self.assertEqual(probe.project_uuid(PROJECT.upper()), PROJECT)
        for ident in ("-1", PROJECT.replace("-", ""), "invalid"):
            with self.assertRaises(argparse.ArgumentTypeError):
                probe.project_uuid(ident)

    def test_exit_codes_and_output_do_not_include_lab_details(self):
        argv = ["--lab-endpoint", LAB, "--confirm-isolated-lab", "--expect", "allowed", "--project-id", PROJECT]
        for observed, code in [("allowed", 0), ("denied", 1), ("inconclusive", 2)]:
            out = StringIO()
            scripted = {"observed": observed, "baseline": "ok", "discovery": "not_checked"}
            with (patch.dict(os.environ, {"CKS_API_KEY": "dummy_key", "CKS_SECRET_KEY": "dummy_secret"}),
                  patch.object(probe, "check", return_value=scripted), redirect_stdout(out)):
                self.assertEqual(probe.main(argv), code)
            self.assertEqual(json.loads(out.getvalue()), {**scripted, "expected": "allowed", "scope": "project"})
            for private in (LAB, PROJECT, "dummy_key", "dummy_secret"):
                self.assertNotIn(private, out.getvalue())

    def test_missing_lab_confirmation_or_credentials_prevents_client_creation(self):
        argv = ["--lab-endpoint", LAB, "--expect", "allowed"]
        with patch.dict(os.environ, {}, clear=True), patch.object(probe, "LabClient") as client:
            for args in (argv, [*argv, "--confirm-isolated-lab"]):
                with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as ex:
                    probe.main(args)
                self.assertEqual(ex.exception.code, 2)
            client.assert_not_called()


if __name__ == "__main__":
    unittest.main()
