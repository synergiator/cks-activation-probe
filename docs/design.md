# Decision record: probe the rollout, don't perform it

## Question

Can an operator turn on CloudStack Kubernetes Service (CKS) globally while offering it only to selected accounts during a closed beta? Can a project narrow that access further? We want observations an operator can repeat in an isolated lab before making any rollout decision.

## Decision 1: global activation is not tenant entitlement

Use `cloud.kubernetes.service.enabled` as the installation-wide switch. For a beta, start with dedicated beta accounts and their own Dynamic Role; keep a separate standard test account. Explicitly review the CKS API rules and their order on the installed build. A discovery entry or UI tab is not an authorization verdict. Separate accounts are preferable to trying to make a single account "beta only inside project A."

A Project Role is an additional restriction for members in project context, not a grant above the account role. Project administrators do not receive the same Project Role restrictions as ordinary members. An account-level allow can still apply outside a project. Do not treat project rules as a standalone boundary. For a durable account/project product entitlement, prefer an explicit upstream feature design rather than presenting a role workaround as a native toggle. No upstream changes are proposed or submitted by this repository.

## Decision 2: one read-only CKS action

Use the documented `listKubernetesClusters` call, without wildcards or a cluster ID. An accepted empty list is still accepted. Where present, record `listApis` as discovery, not enforcement. Do not perform writes, ask for kubeconfigs, or require a running cluster. An accepted list cannot establish provisioning readiness, data separation, or access policy for other CKS commands. Run a full operator-reviewed acceptance process before a production rollout.

## Primary references

- [CloudStack 4.23 CKS administration guide](https://docs.cloudstack.apache.org/en/4.23.0.0/plugins/cloudstack-kubernetes-service.html) — installation-wide enablement and management-server restart.
- [CloudStack 4.23 account roles](https://docs.cloudstack.apache.org/en/4.23.0.0/adminguide/accounts.html) and [project roles](https://docs.cloudstack.apache.org/en/4.23.0.0/adminguide/projects.html) — the two authorization layers.
- [4.23 API reference: listKubernetesClusters](https://cloudstack.apache.org/api/apidocs-4.23/apis/listKubernetesClusters.html) and [listApis](https://cloudstack.apache.org/api/apidocs-4.23/apis/listApis.html) — read operations, not evidence of entitlement by themselves.
- [4.23.0.0 project access checker](https://github.com/apache/cloudstack/blob/4.23.0.0/plugins/acl/project-role-based/src/main/java/org/apache/cloudstack/acl/ProjectRoleBasedApiAccessChecker.java) and [UI compute menu](https://github.com/apache/cloudstack/blob/4.23.0.0/ui/src/config/section/compute.js) — project member behavior and account-level menu metadata.

The 4.23 branch above is a reference point, not a recommendation to deploy that patch level. Consult the [official security advisories](https://cloudstack.apache.org/security/) and use a supported, patched build appropriate to your lab.

## Second-pass review: add a positive control and bound the claims

A single refusal cannot distinguish a policy mismatch from a bad credential, invalid project, or failed transport. First run a known read-only IaaS list with the same credentials and scope. Stop if it is not accepted. Only recognize explicit CloudStack refusal/disabled messages from the reference build; unknown replies stay inconclusive. Compare the positive beta and standard cases in the same change window rather than treating one result as a standalone rollout gate.

Discovery stays advisory and account-only. The [4.23 discovery implementation](https://github.com/apache/cloudstack/blob/4.23.0.0/plugins/api/discovery/src/main/java/org/apache/cloudstack/discovery/ApiDiscoveryServiceImpl.java) can take a key-specific path. It is a separate observation from invoking the command. Tests pin the distinctions between an accepted empty list, an explicit refusal, and generic errors. They also cover the signed POST, transport limits, and no request after a failed baseline.
