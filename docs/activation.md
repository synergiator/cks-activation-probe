# Install and operate a CKS project gate

This is a **project-role gate**, not a project-specific CKS feature flag. An operator enables CKS globally; a dedicated beta account's Dynamic Role allows the CKS APIs approved for that account. The CLI installs and flips an additional rule on **one project role**. It does not turn on CKS globally, grant account permissions, assign members, or create a cluster.

The gate applies to ordinary members assigned that role in that project. A project administrator is not a suitable test identity, and this gate does not restrict the beta account outside the project. If the requirement is *only this project, never outside it*, do not use this as an isolation boundary.

## 1. Stage the lab before turning on CKS

1. Use a disposable, patched lab with CKS off. Keep a standard account and a separate beta account. In **Dynamic Roles**, verify that the standard account denies CKS and that the beta account allows only the exact CKS APIs you have reviewed for that release. Include `listKubernetesClusters` for verification and allow `listVirtualMachines` for the probe's baseline. Review rule order and any API-key restrictions before using either identity.
2. In the target project, create an **empty, dedicated project role** for this gate. Do not reuse a role with other policy or existing members. Record the project's UUID and exact displayed name, and the role's UUID and exact displayed name. The UUID selects the object; the name is a case-sensitive assertion against typos, the wrong project, or a rename. Never use the name as a fallback lookup.
3. Copy the example to a local manifest, then replace all five placeholder values. The manifest is not a credential store. Use the exact HTTPS lab API URL; check the endpoint separately if your lab is cloned or restored, since clones can share object IDs and names.

   ```sh
   mkdir -p .local
   cp examples/project-activation.json .local/project-activation.json
   ```

4. Load scoped operator credentials into `CKS_ACTIVATION_API_KEY` and `CKS_ACTIVATION_SECRET_KEY`. Use a designated project administrator whose account and key permit the documented project and role APIs. Do not use a root admin key just to run this CLI. Use separate ordinary beta member credentials for the read-only probe.

## 2. Install the closed gate

```sh
python3 activate_project.py install --config .local/project-activation.json --confirm-isolated-lab
python3 activate_project.py install --config .local/project-activation.json --confirm-isolated-lab --apply
```

The first command is a dry run. The second installs one `*Kubernetes*` **DENY** rule if the verified project role is empty. The rule is deliberately broad at the project layer: an ALLOW there can only let through what the beta account and API key already permit. Do not use a broad CKS allow on the account role. Check the API list on upgrades. The CLI refuses unrelated rules, a name mismatch, an inactive project, or an unexpected response. Re-running install on an already closed gate is a no-op; it never resets an open gate.

After `status` reports `denied`, assign this dedicated role to the intended **ordinary beta project members** using CloudStack's project member settings. Check their assignments, including per-user role overrides. The CLI neither makes nor audits assignments; the gate cannot affect a member who does not have the role. Keep a non-project beta case and, if applicable, an ordinary member in a separately restricted project as controls.

## 3. Enable globally, then open this gate

1. Separately, a lab administrator sets `cloud.kubernetes.service.enabled=true` in Global Settings and follows the [matching CKS guide](https://docs.cloudstack.apache.org/en/4.23.0.0/plugins/cloudstack-kubernetes-service.html) for the management-server restart. Do not start with global enablement on a shared cloud. From an ordinary beta account, confirm the account control is `allowed`, the standard control is `denied`, and the target project with the staged role is `denied` before proceeding.
2. Preview and apply the project change:

   ```sh
   python3 activate_project.py activate --config .local/project-activation.json --confirm-isolated-lab
   python3 activate_project.py activate --config .local/project-activation.json --confirm-isolated-lab --apply
   ```

   Activation changes the single installed rule from DENY to ALLOW and reads back the rule. It does not create a missing gate, and running it again on an already open gate does nothing. `allowed` here is **stored policy**, not proof that the member can use CKS.
3. Use the same member identity and the UUID from the manifest to run [`probe.py`](../README.md#quick-start) with `--project-id <PROJECT_UUID> --expect allowed`. Repeat the standard account and any restricted-project controls to check they still deny the list call. Use the [lab runbook](runbook.md) for the full matrix. A list result does not verify provisioning or other CKS APIs.

## 4. Roll back or recover an uncertain write

```sh
python3 activate_project.py status --config .local/project-activation.json --confirm-isolated-lab
python3 activate_project.py deactivate --config .local/project-activation.json --confirm-isolated-lab --apply
```

`deactivate` returns the same rule to DENY. Verify with the member probe and `--expect denied`. It does not disable CKS globally, delete resources, or stop running workloads. Review workload ownership and operational access before closing a gate once it has been used to provision clusters. Run one policy writer at a time; CloudStack's API does not provide an atomic compare-and-set. If an apply reports an uncertain outcome, inspect `status` and the project UI before retrying. The CLI does not retry or roll back automatically.

The CLI uses the [4.23 project lookup](https://cloudstack.apache.org/api/apidocs-4.23/apis/listProjects.html), [project-role lookup](https://cloudstack.apache.org/api/apidocs-4.23/apis/listProjectRoles.html), [rule listing](https://cloudstack.apache.org/api/apidocs-4.23/apis/listProjectRolePermissions.html), [rule creation](https://cloudstack.apache.org/api/apidocs-4.23/apis/createProjectRolePermission.html), and [rule update](https://cloudstack.apache.org/api/apidocs-4.23/apis/updateProjectRolePermission.html). Verify the workflow on your patched lab version before relying on it.

The CLI is covered by offline tests with synthetic CloudStack responses. No live installation was changed or validated by those tests.
