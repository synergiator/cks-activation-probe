"""One read-only CKS activation check against a disposable CloudStack lab."""

import argparse
import base64
from datetime import datetime, timedelta, timezone
import hmac
import json
import os
import re
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import UUID

CKS = "listKubernetesClusters"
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


class LabClient:
    def __init__(self, endpoint, key, secret):
        self.endpoint = endpoint
        self.key = key
        self.secret = secret
        # Do not send signed requests through ambient proxies or redirects.
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def post(self, command, params):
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
            with response:
                status = response.getcode()
                raw = response.read(MAX_BODY + 1)
            if len(raw) > MAX_BODY:
                return status, None
            return status, json.loads(raw)
        except (URLError, OSError, ValueError, RecursionError):
            return None, None


def classify(status, data):
    if not isinstance(data, dict) or len(data) != 1:
        return "inconclusive"
    envelope, payload = next(iter(data.items()))
    if envelope not in (CKS.lower() + "response", "errorresponse") or not isinstance(payload, dict):
        return "inconclusive"
    if "errorcode" in payload:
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
    if status != 200 or envelope == "errorresponse":
        return "inconclusive"
    count = payload.get("count")
    rows = payload.get("kubernetescluster")
    if (not payload or (type(count) is int and count == 0 and rows in (None, []))
            or (type(count) is int and isinstance(rows, list) and 0 < len(rows) <= count
                and all(isinstance(row, dict) for row in rows))):
        return "allowed"
    return "inconclusive"


def check(client, project_id):
    params = {"page": "1", "pagesize": "1", "listall": "false"}
    if project_id:
        params["projectid"] = project_id
    return {"observed": classify(*client.post(CKS, params))}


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
