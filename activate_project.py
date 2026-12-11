"""Install or flip a dedicated CKS Project Role rule in an isolated CloudStack lab."""

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re

from probe import LabClient, TOKEN, lab_endpoint, list_rows, project_uuid, unique_keys

PROJECTS = "listProjects"
ROLES = "listProjectRoles"
RULES = "listProjectRolePermissions"
CREATE = "createProjectRolePermission"
UPDATE = "updateProjectRolePermission"
RULE = "*Kubernetes*"
MARKER = "Managed by cks-activation-probe"


class GateError(ValueError):
    """A safe operator-facing error that does not echo a raw API reply."""


class GateClient(LabClient):
    commands = frozenset((PROJECTS, ROLES, RULES, CREATE, UPDATE))


@dataclass(frozen=True)
class Target:
    lab_endpoint: str
    project_id: str
    project_name: str
    project_role_id: str
    project_role_name: str

    @classmethod
    def load(cls, path):
        try:
            with Path(path).open("rb") as stream:
                raw = stream.read(16385)
            if len(raw) > 16384:
                raise ValueError
            fields = json.loads(raw, object_pairs_hook=unique_keys)
            if (not isinstance(fields, dict) or set(fields) != set(cls.__annotations__)
                    or any(not isinstance(value, str) for value in fields.values())):
                raise ValueError
            for field in ("project_name", "project_role_name"):
                if (not fields[field].strip() or len(fields[field]) > 255
                        or re.search(r"[\x00-\x1f\x7f]", fields[field])):
                    raise ValueError
            fields["lab_endpoint"] = lab_endpoint(fields["lab_endpoint"])
            for field in ("project_id", "project_role_id"):
                fields[field] = project_uuid(fields[field])
            return cls(**fields)
        except (OSError, ValueError, argparse.ArgumentTypeError, RecursionError):
            raise GateError("invalid manifest; use the five fields from examples/project-activation.json") from None

    @property
    def scope(self):
        return {"projectid": self.project_id, "projectroleid": self.project_role_id}


def complete_list(client, command, row_key, params):
    status, data = client.post(command, params)
    rows = list_rows(status, data, command, row_key)
    if rows is None or data[command.lower() + "response"].get("count", 0) != len(rows):
        raise GateError(f"{command} did not return a complete, recognized result")
    return rows


def identity(rows, expected_id, expected_name, label):
    if len(rows) != 1 or rows[0].get("id") != expected_id or rows[0].get("name") != expected_name:
        raise GateError(f"{label} UUID and exact name did not match a single result")
    return rows[0]


def rule_identity(row, target):
    if (not isinstance(row, dict) or row.get("projectid") != target.project_id
            or row.get("projectroleid") != target.project_role_id or row.get("rule") != RULE
            or row.get("description") != MARKER):
        raise GateError("unexpected rule or scope; refusing to modify this project role")
    ident, permission = row.get("id"), row.get("permission")
    if not isinstance(ident, str) or not isinstance(permission, str) or permission.lower() not in {"allow", "deny"}:
        raise GateError("unexpected rule UUID or permission")
    try:
        return project_uuid(ident), {"allow": "allowed", "deny": "denied"}[permission.lower()]
    except argparse.ArgumentTypeError:
        raise GateError("unexpected rule UUID or permission") from None


def read_gate(client, target):
    project = identity(complete_list(client, PROJECTS, "project", {"id": target.project_id, "listall": "true"}),
                       target.project_id, target.project_name, "project")
    if str(project.get("state", "")).lower() != "active":
        raise GateError("the verified project is not active")
    role = identity(complete_list(client, ROLES, "projectrole", target.scope),
                    target.project_role_id, target.project_role_name, "project role")
    if role.get("projectid") != target.project_id:
        raise GateError("the project role does not belong to the verified project")
    rules = complete_list(client, RULES, "projectrolepermission", target.scope)
    if not rules:
        return None, "missing"
    if len(rules) != 1 or rules[0].get("projectrolename") != target.project_role_name:
        raise GateError("expected an empty role or exactly one installed gate rule")
    return rule_identity(rules[0], target)


def response_body(reply, command):
    status, data = reply
    envelope = command.lower() + "response"
    if status == 200 and isinstance(data, dict) and set(data) == {envelope}:
        if isinstance(data[envelope], dict) and "errorcode" not in data[envelope]:
            return data[envelope]
    raise GateError("unrecognized write acknowledgement")


def operate(client, target, action, apply):
    ident, state = read_gate(client, target)
    result = {"action": action, "prior": state, "state": state, "result": "verified"}
    if action == "status":
        return result
    desired = "allowed" if action == "activate" else "denied"
    result["desired"] = desired
    if state == desired:
        return {**result, "result": "no_change"}
    if action == "install" and state != "missing":
        raise GateError("the installed gate is open; use deactivate to close it")
    if action != "install" and state == "missing":
        raise GateError("no installed gate; run install first")
    if not apply:
        return {**result, "result": "plan"}
    try:
        if action == "install":
            body = response_body(client.post(CREATE, {**target.scope, "rule": RULE, "permission": "deny",
                                                       "description": MARKER}), CREATE)
            ident, created = rule_identity(body.get("projectrolepermission"), target)
            if created != desired:
                raise GateError("created gate was not closed")
        else:
            body = response_body(client.post(UPDATE, {**target.scope, "projectrolepermissionid": ident,
                                                       "permission": "allow" if desired == "allowed" else "deny"}), UPDATE)
            if body.get("success") is not True:
                raise GateError("write not acknowledged")
        if read_gate(client, target) != (ident, desired):
            raise GateError("gate read-back did not match")
    except GateError:
        raise GateError("write outcome uncertain; inspect status and the project UI before retrying") from None
    return {**result, "state": desired, "result": "applied"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("status", "install", "activate", "deactivate"))
    parser.add_argument("--config", required=True, help="local manifest, without credentials")
    parser.add_argument("--confirm-isolated-lab", action="store_true", required=True)
    parser.add_argument("--apply", action="store_true", help="write at most one project-role rule; default is dry run")
    args = parser.parse_args(argv)
    if args.action == "status" and args.apply:
        parser.error("status is read-only and does not accept --apply")
    try:
        target = Target.load(args.config)
        key, secret = (os.environ.get(name, "") for name in ("CKS_ACTIVATION_API_KEY", "CKS_ACTIVATION_SECRET_KEY"))
        if not TOKEN.fullmatch(key) or not TOKEN.fullmatch(secret):
            raise GateError("set CKS_ACTIVATION_API_KEY and CKS_ACTIVATION_SECRET_KEY for the project operator")
        result = operate(GateClient(target.lab_endpoint, key, secret), target, args.action, args.apply)
    except GateError as error:
        print(json.dumps({"action": args.action, "error": str(error)}, sort_keys=True))
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
