from contextlib import redirect_stdout, redirect_stderr
from dataclasses import asdict
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import activate_project as gate
import probe

ROOT = Path(__file__).resolve().parents[1]
TARGET = gate.Target.load(ROOT / "examples/project-activation.json")
RULE_ID = "33333333-3333-4333-8333-333333333333"


def listing(command, tag, rows, count=None):
    if count is None:
        count = len(rows)
    return 200, {command.lower() + "response": {"count": count, tag: rows} if count else {}}


class Lab:
    def __init__(self, permission=None):
        self.project = {"id": TARGET.project_id, "name": TARGET.project_name, "state": "Active"}
        self.role = {"id": TARGET.project_role_id, "name": TARGET.project_role_name, "projectid": TARGET.project_id}
        self.permission = permission
        self.calls = []
        self.duplicates = False
        self.modified = {}
        self.write_reply = None
        self.freeze_update = False

    def rule(self):
        return {"id": RULE_ID, **TARGET.scope, "projectrolename": TARGET.project_role_name, "rule": gate.RULE,
                "description": gate.MARKER, "permission": self.permission, **self.modified}

    def post(self, command, params):
        self.calls.append((command, params))
        if command == gate.PROJECTS:
            return listing(command, "project", [self.project])
        if command == gate.ROLES:
            return listing(command, "projectrole", [self.role])
        if command == gate.RULES:
            rows = [self.rule()] if self.permission else []
            return listing(command, "projectrolepermission", rows, 2 if self.duplicates else None)
        if self.write_reply is not None:
            return self.write_reply
        if command == gate.CREATE:
            self.permission = params["permission"]
            return 200, {"createprojectrolepermissionresponse": {"projectrolepermission": self.rule()}}
        if command == gate.UPDATE:
            if not self.freeze_update:
                self.permission = params["permission"]
            return 200, {"updateprojectrolepermissionresponse": {"success": True}}
        raise AssertionError(command)

    @property
    def writes(self):
        return [(cmd, fields) for cmd, fields in self.calls if cmd in {gate.CREATE, gate.UPDATE}]


class GateTests(unittest.TestCase):
    def test_uuid_selects_project_name_only_compares(self):
        lab = Lab("DENY")
        result = gate.operate(lab, TARGET, "status", False)
        self.assertEqual(result["state"], "denied")
        self.assertEqual(lab.calls, [(gate.PROJECTS, {"id": TARGET.project_id, "listall": "true"}),
                                     (gate.ROLES, TARGET.scope), (gate.RULES, TARGET.scope)])

    def test_install_plan_then_one_closed_rule_and_readback(self):
        lab = Lab()
        plan = gate.operate(lab, TARGET, "install", False)
        self.assertEqual((plan["result"], plan["state"], plan["desired"]), ("plan", "missing", "denied"))
        self.assertFalse(lab.writes)
        result = gate.operate(lab, TARGET, "install", True)
        self.assertEqual((result["result"], result["state"]), ("applied", "denied"))
        self.assertEqual(lab.writes, [(gate.CREATE, {**TARGET.scope, "description": gate.MARKER,
                                                   "rule": gate.RULE, "permission": "deny"})])
        self.assertEqual(lab.calls[-1][0], gate.RULES)
        self.assertEqual(gate.operate(lab, TARGET, "install", True)["result"], "no_change")
        self.assertEqual(len(lab.writes), 1)

    def test_activate_and_deactivate_flip_only_the_installed_rule(self):
        lab = Lab("deny")
        self.assertEqual(gate.operate(lab, TARGET, "activate", False)["result"], "plan")
        self.assertFalse(lab.writes)
        for action, state in (("activate", "allowed"), ("deactivate", "denied")):
            self.assertEqual(gate.operate(lab, TARGET, action, True)["state"], state)
            self.assertEqual(gate.operate(lab, TARGET, action, True)["result"], "no_change")
        self.assertEqual(lab.writes, [(gate.UPDATE, {**TARGET.scope, "projectrolepermissionid": RULE_ID,
                                                   "permission": permission}) for permission in ("allow", "deny")])

    def test_mismatched_identity_or_inactive_project_never_writes(self):
        for obj, field, bad in (("project", "name", "CKS-beta-lab"), ("project", "id", RULE_ID),
                                ("project", "state", "Suspended"), ("role", "name", "other role"),
                                ("role", "id", RULE_ID), ("role", "projectid", RULE_ID)):
            with self.subTest(field=field):
                lab = Lab("deny")
                getattr(lab, obj)[field] = bad
                with self.assertRaises(gate.GateError):
                    gate.operate(lab, TARGET, "activate", True)
                self.assertFalse(lab.writes)

    def test_incomplete_or_unmanaged_rules_never_write(self):
        lab = Lab("deny")
        lab.duplicates = True
        with self.assertRaises(gate.GateError):
            gate.operate(lab, TARGET, "activate", True)
        self.assertFalse(lab.writes)
        for field, bad in (("rule", "listKubernetesClusters"), ("description", "Manual rule"),
                           ("projectid", RULE_ID), ("projectroleid", RULE_ID), ("id", "123")):
            lab = Lab("deny")
            lab.modified[field] = bad
            with self.assertRaises(gate.GateError):
                gate.operate(lab, TARGET, "activate", True)
            self.assertFalse(lab.writes)

    def test_missing_gate_cannot_open_and_install_does_not_close_an_open_gate(self):
        for initial, action in ((None, "activate"), (None, "deactivate"), ("allow", "install")):
            lab = Lab(initial)
            with self.assertRaises(gate.GateError):
                gate.operate(lab, TARGET, action, True)
            self.assertFalse(lab.writes)

    def test_ambiguous_acknowledgement_or_failed_readback_does_not_retry(self):
        for reply, freeze in (((None, None), False), ((200, {"updateprojectrolepermissionresponse": {"success": False}}), False),
                              (None, True)):
            lab = Lab("deny")
            lab.write_reply, lab.freeze_update = reply, freeze
            with self.assertRaisesRegex(gate.GateError, "write outcome uncertain"):
                gate.operate(lab, TARGET, "activate", True)
            self.assertEqual(len(lab.writes), 1)

    def test_probe_stays_read_only_and_gate_has_no_global_mutations(self):
        self.assertEqual(probe.LabClient.commands & gate.GateClient.commands, set())
        self.assertNotIn("updateConfiguration", gate.GateClient.commands)
        with self.assertRaises(ValueError):
            probe.LabClient(TARGET.lab_endpoint, "dummy_key", "dummy_secret").post(gate.UPDATE, {})

    def test_manifest_is_strict_and_does_not_accept_credentials(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "target.json"
            for extra in ({"api_key": "dummy"}, {"project_id": "not a uuid"}, {"project_name": ""},
                          {"lab_endpoint": "https://user@cloudstack.lab.example/client/api"}):
                path.write_text(json.dumps({**asdict(TARGET), **extra}))
                with self.assertRaisesRegex(gate.GateError, "invalid manifest"):
                    gate.Target.load(path)
            path.write_text(json.dumps(asdict(TARGET))[:-1] + ',"project_id":"' + RULE_ID + '"}')
            with self.assertRaisesRegex(gate.GateError, "invalid manifest"):
                gate.Target.load(path)

    def test_cli_requires_lab_confirmation_and_separate_operator_credentials(self):
        args = ["activate", "--config", str(ROOT / "examples/project-activation.json"), "--apply"]
        with patch.object(gate, "GateClient") as client, patch.dict(os.environ, {
            "CKS_API_KEY": "dummy_key", "CKS_SECRET_KEY": "dummy_secret",
        }, clear=True):
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                gate.main(args)
            with redirect_stdout(StringIO()):
                self.assertEqual(gate.main([*args, "--confirm-isolated-lab"]), 2)
            client.assert_not_called()


if __name__ == "__main__":
    unittest.main()
