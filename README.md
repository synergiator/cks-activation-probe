# CKS activation probe

A read-only lab probe for **Apache CloudStack Kubernetes Service (CKS)**. It checks whether one lab identity can call `listKubernetesClusters` before or after an operator enables CKS globally. Run it with separate standard and beta accounts to see whether their effective API access matches the rollout plan.

**`probe.py` changes nothing.** It does not enable CKS, edit roles, provision clusters, or retrieve kubeconfigs. An accepted empty list is a valid result; it does not establish provisioning readiness or certify isolation. This is an independent experiment, not an Apache CloudStack project.

## Quick start

1. Use a disposable CloudStack installation you administer, a trusted HTTPS API endpoint, and Python 3.10 or later. The standard library is enough.
2. Load the chosen lab identity's API credentials into `CKS_API_KEY` and `CKS_SECRET_KEY` in your shell using your local secret manager. Don't put the values in command arguments, shell history, or files in this repository.
3. From the repository root, run:

   ```sh
   python3 probe.py --lab-endpoint https://cloudstack.lab.example/client/api \
     --confirm-isolated-lab --expect allowed
   ```

   Replace the example URL. For a project check, also supply `--project-id` with one project UUID. No request is sent without the explicit lab confirmation. It is an operator acknowledgement, not a check that the endpoint really is isolated.

Example output:

```json
{"baseline":"ok","discovery":"not_listed","expected":"allowed","observed":"allowed","scope":"account"}
```

- `baseline` checks a small `listVirtualMachines` request in the same scope. If it fails, the CKS call is skipped and the result is inconclusive.
- `discovery` is an advisory account-level `listApis` signal. It is not checked in project scope and never changes the verdict.
- `observed` is `allowed` for a valid CKS list response, `denied` for a recognized command refusal, `disabled` for the explicit disabled-plugin error, or `inconclusive` otherwise. A refusal does not identify which rule caused it.
- **Exit codes:** `0` matched the expectation; `1` conclusive mismatch; `2` inconclusive or invalid invocation. A generic HTTP 401, unknown response, or unavailable API is not evidence that the beta boundary is working.

See the [lab runbook](docs/runbook.md) for the before/after matrix and troubleshooting, and the [decision record](docs/design.md) for why account roles are the primary rollout control.

## Install or activate a project gate

See [project activation and rollback](docs/activation.md) for the manifest and `activate_project.py`. It verifies the project and role by UUID plus exact name, previews changes by default, and manages only the dedicated project rule. Global activation and account roles are separate.

## Validate offline

```sh
python3 -m unittest discover -s tests -v
```

Tests use synthetic CloudStack replies and a mocked transport; they make no network requests and need no credentials. Behavior is grounded in CloudStack 4.23 documentation/source, but has not been validated against a running installation.
