"""One read-only CKS activation check against a disposable CloudStack lab."""

import argparse
import base64
from datetime import datetime, timedelta, timezone
import hmac
from http.client import HTTPException
import json
import os
import re
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import UUID

CKS = "listKubernetesClusters"
BASELINE = "listVirtualMachines"
DISCOVERY = "listApis"
COMMANDS = frozenset((CKS, BASELINE, DISCOVERY))
MAX_BODY = 2 * 1024 * 1024
TOKEN = re.compile(r"[A-Za-z0-9_+/=\-]+")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def lab_endpoint(value):
    try:
        parts = urlsplit(value)
        # Reading the port also checks its syntax and range.
        port = parts.port
        if (parts.scheme == "https" and parts.hostname and port != 0
                and parts.username is None and parts.password is None
                and parts.path == "/client/api"
                and not re.search(r"[\s?#\\\x00-\x1f\x7f]", value)):
            return value
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("use an HTTPS lab URL ending in /client/api, with no userinfo, query or fragment")


def project_uuid(value):
    try:
        ident = UUID(value)
        if str(ident) == value.lower():
            return str(ident)
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("use one canonical project UUID")


def signed_form(command, params, key, secret, now):
    expires = (now + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    fields = dict(params, apikey=key, command=command, response="json",
                  signatureversion="3", expires=expires)
    canonical = urlencode(sorted(fields.items()), quote_via=quote).lower()
    signature = hmac.digest(secret.encode("ascii"), canonical.encode("ascii"), "sha1")
    fields["signature"] = base64.b64encode(signature).decode("ascii")
    return urlencode(fields).encode("ascii")


def unique_keys(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("duplicate JSON key")
        result[name] = value
    return result


class LabClient:
    commands = COMMANDS

    def __init__(self, endpoint, key, secret):
        self.endpoint = endpoint
        self.key = key
        self.secret = secret
        # Do not send signed requests through ambient proxies or redirects.
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def post(self, command, params):
        if command not in self.commands:
            raise ValueError("unsupported probe command")
        body = signed_form(command, params, self.key, self.secret, datetime.now(timezone.utc))
        request = Request(self.endpoint, data=body, method="POST", headers={
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
        })
        try:
            try:
                response = self.opener.open(request, timeout=10)
            except HTTPError as error:
                response = error  # A documented CloudStack error may be useful evidence.
            with response as reply:
                status = reply.getcode()
                raw = reply.read(MAX_BODY + 1)
            if len(raw) > MAX_BODY:
                return status, None
            return status, json.loads(raw, object_pairs_hook=unique_keys)
        except (URLError, OSError, HTTPException, ValueError, RecursionError):
            return None, None


def list_rows(status, data, command, row_key):
    # CloudStack omits count and the row array on an empty result.
    if status != 200 or not isinstance(data, dict) or set(data) != {command.lower() + "response"}:
        return None
    payload = data[command.lower() + "response"]
    if not isinstance(payload, dict) or not set(payload).issubset({"count", row_key}):
        return None
    if not payload:
        return []
    count = payload.get("count")
    rows = payload.get(row_key, [])
    if type(count) is not int or not isinstance(rows, list):
        return None
    if (count == 0 and not rows) or (0 < len(rows) <= count and all(isinstance(row, dict) for row in rows)):
        return rows
    return None


def classify(status, data):
    if not isinstance(data, dict) or len(data) != 1:
        return "inconclusive"
    envelope, payload = next(iter(data.items()))
    if envelope not in (CKS.lower() + "response", "errorresponse") or not isinstance(payload, dict):
        return "inconclusive"
    if "errorcode" in payload:
        if "count" in payload or "kubernetescluster" in payload:
            return "inconclusive"
        code, message = payload.get("errorcode"), payload.get("errortext")
        if not isinstance(message, str):
            return "inconclusive"
        if status == code == 530 and message.strip() == "Kubernetes Service plugin is disabled":
            return "disabled"
        if status == code == 401 and message.strip() == (
            f"The given command '{CKS}' either does not exist, is not available for user."
        ):
            return "denied"
        if status == code == 531 and message.strip() == (
            f"The API {CKS} is denied for the user's/account's project role."
        ):
            return "denied"
        return "inconclusive"
    return "allowed" if list_rows(status, data, CKS, "kubernetescluster") is not None else "inconclusive"


def discovery_hint(status, data):
    apis = list_rows(status, data, DISCOVERY, "api")
    if apis is None or any(not isinstance(api.get("name"), str) for api in apis):
        return "unknown"
    return "listed" if any(api["name"] == CKS for api in apis) else "not_listed"


def check(client, project_id):
    params = {"page": "1", "pagesize": "1", "listall": "false"}
    if project_id:
        params["projectid"] = project_id
    baseline = list_rows(*client.post(BASELINE, params), BASELINE, "virtualmachine")
    if baseline is None:
        return {"baseline": "failed", "observed": "inconclusive", "discovery": "not_checked"}
    observed = classify(*client.post(CKS, params))
    # Discovery is an account-level diagnostic; it never changes the verdict.
    discovery = "not_checked" if project_id else discovery_hint(*client.post(DISCOVERY, {"name": CKS}))
    return {"baseline": "ok", "observed": observed, "discovery": discovery}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lab-endpoint", required=True, type=lab_endpoint)
    parser.add_argument("--confirm-isolated-lab", action="store_true", required=True)
    parser.add_argument("--project-id", type=project_uuid)
    parser.add_argument("--expect", required=True, choices=("allowed", "denied", "disabled"))
    args = parser.parse_args(argv)
    key, secret = (os.environ.get(name, "") for name in ("CKS_API_KEY", "CKS_SECRET_KEY"))
    if not TOKEN.fullmatch(key) or not TOKEN.fullmatch(secret):
        parser.error("set CKS_API_KEY and CKS_SECRET_KEY to the lab identity's API credentials")
    result = check(LabClient(args.lab_endpoint, key, secret), args.project_id)
    result.update(expected=args.expect, scope="project" if args.project_id else "account")
    print(json.dumps(result, sort_keys=True))
    return 2 if result["observed"] == "inconclusive" else int(result["observed"] != args.expect)


if __name__ == "__main__":
    raise SystemExit(main())
