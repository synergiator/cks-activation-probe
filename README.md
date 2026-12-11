# CKS activation probe

A read-only lab probe for **Apache CloudStack Kubernetes Service (CKS)**. Its purpose is to tell whether a particular lab identity can call `listKubernetesClusters`, before or after an operator enables CKS globally. It does not enable the service, provision Kubernetes, or change role policy.

The working design is in [the rollout decision record](docs/design.md). This is an independent experiment, not an Apache CloudStack project.

## Run one observation

Use Python 3.10+ and a disposable CloudStack installation you administer. The HTTPS API must have a certificate trusted by Python. Use a lab identity's existing API credentials in `CKS_API_KEY` and `CKS_SECRET_KEY`; don't put the values on the command line or in the repository. The probe uses an expiring signed POST for the read-only list command, without redirects or environment proxies.

```sh
python3 probe.py --lab-endpoint https://cloudstack.lab.example/client/api \
  --confirm-isolated-lab --expect allowed
```

Use `--project-id` with a single intended project UUID for a project check. The output is JSON with an observation, expected result and scope. Exit status `0` means a match, `1` a conclusive mismatch, and `2` an inconclusive observation or invalid invocation. A `denied` result means the server refused this command; it does not attribute the refusal to a particular role rule.
