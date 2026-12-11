# Lab runbook: observe a closed-beta rollout

To install the closed gate and later open or close it from the CLI, follow [project activation and rollback](activation.md). This runbook describes the independent member checks.

## Set up the control cases

Use a disposable, non-production CloudStack installation with no customer data, supported security updates, and time synchronized with the machine running the probe. Here, *isolated* describes the test installation, not a CloudStack Isolated Network. Use a short-lived lab API key for each standard or beta identity; don't use root or domain administrator keys. The TLS certificate must chain to a CA trusted by Python. For a private CA, supply the approved CA bundle via `SSL_CERT_FILE`; never disable certificate verification.

Use two ordinary accounts in equivalent contexts: a **standard** account and a dedicated **beta** account. As an operator, verify Dynamic Roles are active, review their CKS rules and order, and make sure both identities can run the baseline `listVirtualMachines` call. If using scoped API keys, verify their policy too: key and account permissions are both in scope of what you observe. For optional project rows, use a beta identity that is an ordinary member of both test projects, not a project administrator. Keep the baseline permitted in both projects.

## Run the matrix

| Phase | Identity and context | `--expect` | What this row can show |
| --- | --- | --- | --- |
| Before activation | Beta account, no project | `disabled` | Explicit disabled-plugin reply if the installed build exposes it. Otherwise mark the row inconclusive. |
| After activation | Beta account, no project | `allowed` | The positive control: the CKS list API is callable. |
| After activation | Standard account, no project | `denied` | A recognized refusal while CKS is active for the beta control. |
| Optional | Same beta identity, allowed project | `allowed` | The ordinary member can call the list API in that project. |
| Optional | Same beta identity, restricted project | `denied` | The ordinary member encounters the additional project restriction for this call. |

1. Confirm the recorded value of `cloud.kubernetes.service.enabled` and make the before observation. Do not turn off a service that is already in use just to populate the matrix.
2. Separately from the probe, have the lab operator set the global switch to `true` and follow the [version-matched administration guide](https://docs.cloudstack.apache.org/en/4.23.0.0/plugins/cloudstack-kubernetes-service.html) for management-server restart. Record the effective setting, server version, and role intent. The probe does not read or change the setting.
3. Reload credentials between cases. Run the after cases in the same lab and change window. Confirm the beta allow before interpreting a standard denial. `--project-id` signs and sends that exact project UUID for both the baseline and CKS list calls; omit it for the account case.
4. Keep a local table of UTC time, patched CloudStack version, phase, role labels, scope and the sanitized JSON result. Don't attach credentials, request bodies, tenant IDs, cluster output, or management URLs to public reports. Revoke or expire disposable keys after the experiment and restore the lab through the operator's normal process.

## If a result is unclear

- **Baseline failed:** verify trust, clock skew, key validity, API endpoint, and permission to list VMs in that precise account or project. A proxy, stale signature or invalid project can all invalidate a comparison.
- **Baseline passed, CKS inconclusive:** check the operator's logs and release docs. A package without the API, an unknown error shape, a masked refusal, or a backend fault does not establish either denial or disablement. Don't convert arbitrary HTTP 401/403/432 responses into a passing negative check.
- **Discovery disagrees with the command:** record the discrepancy. API discovery is a separate path and may reflect the key rather than a project role. A UI menu entry is not a test of enforcement either.
- **Both accounts are allowed:** investigate the configured role rules and key policy before rollout. An empty list in the standard account is still evidence that the command was accepted, not that it was denied.

Even a clean matrix covers one list API and the tested identities only. No cluster, Kubernetes network path, other CKS operation, or production readiness is validated by this tool.
