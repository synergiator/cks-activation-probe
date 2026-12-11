# CKS activation probe

A read-only lab probe for **Apache CloudStack Kubernetes Service (CKS)**. Its purpose is to tell whether a particular lab identity can call `listKubernetesClusters`, before or after an operator enables CKS globally. It does not enable the service, provision Kubernetes, or change role policy.

The working design is in [the rollout decision record](docs/design.md). This is an independent experiment, not an Apache CloudStack project.
