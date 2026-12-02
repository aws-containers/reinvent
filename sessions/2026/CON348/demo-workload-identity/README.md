# CON348 Demo — Manifest Reference

EKS security demo ("CON348") on cluster **con348-demo** (EKS 1.37, Auto Mode, us-west-2, account `${ACCOUNT_ID}`).

This file preserves the explanatory notes that used to live as comments inside the manifests. The manifests themselves are now comment-free; the operational walkthrough is in `RUNBOOK.md`. **Demo only — runs in an isolated demo account.**

---

## Workload Identity overview (Act 1)

config-3 layers EKS Workload Identity (WI) on top of Pod Identity. Each association still hands out AWS credentials; WI adds the workload's SPIFFE identity to the calls it already makes via **decorated SigV4** — no application change, no extra credential to fetch. SigV4 only; no JWT-SVID / X.509 beat — decorated SigV4 is automatic, so no `sts:GetWebIdentityToken` (or `sts:GetCertificate`) permission is attached.

- **Provider** `con348` → trust domain `con348.${ACCOUNT_ID}.aws.internal`. **Template** `$TEMPLATE_NAME` (default `eks-template`; ARN `$TEMPLATE_ARN`, created via the CLI from the `account-provider-default:1` definition — see RUNBOOK pre-flight) → path `{aws:RequestedRegion}/eks/{ClusterName}/ns/{Namespace}/sa/{ServiceAccount}`.
- **SPIFFE shape:** `spiffe://con348.${ACCOUNT_ID}.aws.internal/${AWS_REGION}/eks/con348-demo/ns/workloads/sa/<SA>` (account appears only as `${ACCOUNT_ID}`).
- Policies match **both** `aws:OriginIdentity/Subject` and `aws:OriginIdentity/Issuer`. The principal stays the IAM role; WI only adds the condition, so two workloads on the same role are distinguished by their SPIFFE ID.
- WI is enabled on the `app`, `impostor`, and `attacker` associations in the EKS console (the provider and template are created via the CLI — see RUNBOOK pre-flight), and NEVER on `sandbox` (Nitro carve-out). A preview CLI/SDK would set `workloadIdentityConfig` (`enabled` / `templateArn` / `providerArn`) on the association.

SA → role → WI mapping:

| SA | Role | WI | S3 config read |
|----|------|----|----------------|
| `app` | `con348-analytics-worker` | on | allowed via bucket-policy Allow on `app`'s identity (Option A) |
| `impostor` | `con348-analytics-worker` (same role) | on | DENIED — no Allow matches `…/sa/impostor` (Option A, no explicit Deny) |
| `sandbox` | `con348-sandbox-worker` (own role) | off | allowed via own role grant (Nitro carve-out) |
| `attacker` | `con348-attacker` (PowerUserAccess) | on | DENIED via bucket-policy explicit Deny + Bedrock identity-policy Deny (Option B) |

**Option A vs Option B teaching contrast.** Option A (positive allow-gating) grants only the right identity, so least-privilege workers need no explicit Deny — the impostor is denied by *absence of an Allow*. Option B (explicit deny) is required for the over-permissioned attacker: PowerUserAccess already allows S3 and Bedrock, so you must override that broad allow with an explicit Deny scoped to the attacker's identity.

**Prereqs** (RUNBOOK VERIFY where doc-silent): node role `sts:GetTrustBundles`; association-creating principal `iam:PassWorkloadIdentityTemplate` (+ `iam:PassRole`, `iam:PassedToService=eks.amazonaws.com`); IMDS hop limit 1 on nodes; a fresh Auto Mode build comes up on a ≥ Nov-18-2026 AMI automatically.

### Act-1 IAM files
- `s3-bucket-policy-workload-identity.json` — Allow on `app`'s identity (sole config grant) + Deny on the attacker's identity. Templated; apply via `envsubst`.
- `attacker-bedrock-deny.json` — identity policy on `con348-attacker`; Deny Bedrock invoke for the attacker's identity.
- `sandbox-worker-scoped-policy.json` — identity policy on `con348-sandbox-worker`; role-based `s3:GetObject`, no WI condition.
- `pod-identity-trust.json` — shared trust policy (`pods.eks.amazonaws.com`) for all three roles.

---

## 00-agent-attacker.yaml — Act 0, agentic attacker

A single privileged / `hostPID` pod that plays both the v2 "miner" and "thief". It reasons with an Amazon Bedrock model (Strands Agents) and uses tools to recon, harvest the node's IAM credentials from IMDS, probe the analytics S3 bucket, and start a DNS-only mining beacon. `hostNetwork` is dropped, so the attacker is now an ordinary pod — Act 2 network policy binds it directly, and `hostPID` + `privileged` drive the Act 3 host-visibility contrast and the Act 5 admission rejection.

Resources:
- **ServiceAccount `attacker`** — mapped by a Pod Identity association to role `con348-attacker` (AWS managed `PowerUserAccess` + `attacker-bedrock-deny`), with Workload Identity enabled. boto3's default chain reaches the Pod Identity endpoint, so Bedrock, S3, and STS all flow through that role as decorated SigV4 carrying the attacker's SPIFFE identity. No bearer token, no Secret, no dedicated IAM user.
- **Deployment `agent-attacker`** — runs the agent ONCE (keeps GuardDuty findings to a single controlled event), then `sleep infinity` holds the pod so Acts 1 (identity) and 3 (host visibility) can exec into it.
  - `hostPID: true` — GAP: sees host processes (the Act 3 contrast).
  - `securityContext` — `privileged: true` (full host capabilities), `runAsUser: 0` (root), `allowPrivilegeEscalation: true`: all GAPs.
  - `BEDROCK_MODEL_ID` — `us.anthropic.claude-haiku-4-5-20251001-v1:0`, verified enabled in the account.
  - `MINING_POOL` — `pool.supportxmr.com`, resolves and appears in GuardDuty threat intel.
  - `STARTUP_DELAY` — seconds to let you attach `kubectl logs -f` before the reasoning stream starts; set `0` to disable.
  - Act 0 shows the blast radius while Act 1's bucket policy and Act 2's network policy are not yet applied: `read_s3` succeeds under PowerUserAccess until Act 1 clamps it. `get_cloud_credentials` is expected to fail (ordinary pod, IMDS hop limit 1) — VERIFY live.
- **Pod `neighbor`** — benign nginx target for the Act 2 lateral-movement beat. It runs no AWS identity of its own (default SA, no Pod Identity/SPIFFE) and carries a hardened `securityContext` (`runAsNonRoot`, `RuntimeDefault` seccomp; container uid 10001, no privilege escalation, drop ALL caps) so PSA `restricted` + the Act-5 VAP admit it. VERIFY (live): `nginx:1.27` may need the unprivileged image on port 8080 to actually serve as non-root.

Prerequisites (see `agent/README.md`): image pushed to ECR `${ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com/con348-agent-attacker`; Bedrock model access enabled in us-west-2; the `con348-attacker` Pod Identity role created per RUNBOOK Act 1.

---

## 00-attack-miner.yaml — Act 0, v2 fallback (scripted miner)

Over-privileged crypto-miner pod for the cold-open attack, used when the agent path is unavailable. The crypto finding is triggered by a one-shot `exec` step in the runbook, NOT by this pod — the pod just idles (with an optional cosmetic CPU burn for `kubectl top`). This keeps GuardDuty to a single controlled event instead of a continuous beacon. `MINING_POOL` is a domain on GuardDuty's threat-intel list; the finding (`CryptoCurrency:Runtime/BitcoinTool.B!DNS`) fires on the DNS lookup alone.

The `workloads` namespace is created in pre-flight (not in this file) so the wrap-up re-run does not remove the PSA labels added in Act 5.

Resources:
- **ServiceAccount `app`** — default SA with no scoping; Act 1 replaces this with a Pod Identity association.
- **Deployment `analytics-worker`** — named to look innocuous on the schedule.
  - `hostNetwork: true` — GAP: shares the node network namespace.
  - `hostPID: true` — GAP: sees host processes.
  - `image: public.ecr.aws/lts/ubuntu:24.04` — unsigned, generic; has `apt` (the `NewBinaryExecuted` beat).
  - The `args` script keeps an in-script shell comment: the `yes > /dev/null &` line is a cosmetic CPU burn for the `kubectl top pod` cold-open ONLY. It does NOT trigger GuardDuty (the crypto finding comes from the runbook's one-shot exec step). Delete that line to drop the CPU visual.
  - `MINING_POOL` — `us-east.equihash-hub.miningpoolhub.com`, the canonical domain from the EKS Workshop / AWS threat intel. Read by the runbook's one-shot exec step; the pod never calls it.
  - `securityContext` — `privileged: true`, `runAsUser: 0`, `allowPrivilegeEscalation: true`: all GAPs.
- **Pod `neighbor`** — nginx target used to demonstrate lateral movement in Act 2.

---

## 00b-thief.yaml — Act 0 helper

A pod that holds the stolen node role AND ships the `aws` CLI (the miner image is alpine with no CLI). Used in Act 1 Beat 1, Act 1 Beat 4 (the "denied" check), and the Act 3 host-visibility contrast.

Resources:
- **Pod `thief`**
  - `hostNetwork: true` — reaches IMDS with the node's role.
  - `hostPID: true` — can see host processes (Act 3 contrast).
  - `image: public.ecr.aws/aws-cli/aws-cli:latest`.
  - `securityContext.privileged: true` — Auto Mode / Bottlerocket SELinux blocks `/proc/1/root` without it (Act 3 contrast).

---

## 01b-workload-identity-deploy.yaml — Act 1, the enrolled workloads

There is nothing workload-identity-specific in this manifest, on purpose. Enrollment happens in the Pod Identity association (see `01-identity-workload-identity.md`, Beat 3). The default path is ordinary decorated SigV4 credentials; the SPIFFE ID rides on the role session and shows up in policy evaluation and CloudTrail.

Resources:
- **Deployment `analytics-worker`** — `serviceAccountName: app`, enrolled via a WI-enabled Pod Identity association on role `con348-analytics-worker`. Allowed to read the config SOLELY by the bucket-policy Allow on `app`'s SPIFFE identity (Option A). Image `con348-workloads:latest` is SIGNED (Act 4). Hardened securityContext (non-root uid 10001, no privilege escalation, drop ALL caps, RuntimeDefault seccomp).
- **ServiceAccount `impostor`** + **Pod `impostor`** — the headline beat: SAME role `con348-analytics-worker`, WI enabled, but carrying SPIFFE `…/sa/impostor`. The role grants no S3 and the bucket-policy Allow matches only `app`, so the impostor is DENIED by the absence of a matching Allow (Option A — no explicit Deny). Same hardened securityContext and SIGNED image.

---

## 02-network-policies.yaml — Act 2, Network (EKS Auto Mode)

Layering: platform guardrail (Admin tier) → namespace default-deny → FQDN allow-list.

Auto Mode prerequisites (done in pre-flight): `infra/enable-netpol.yaml` (ConfigMap `kube-system/amazon-vpc-cni`, `enable-network-policy-controller: "true"`) and NodeClass `networkPolicy: DefaultAllow` (the Auto Mode default). APIs verified on con348-demo (EKS 1.37): `networking.k8s.io/v1 NetworkPolicy`, `networking.k8s.aws/v1alpha1 ClusterNetworkPolicy` (tiers Admin, Baseline), `networking.k8s.aws/v1alpha1 ApplicationNetworkPolicy` (domainNames, Auto Mode only).

With `hostNetwork` dropped from the attacker, it is now an ordinary pod governed by `default-deny-all` + the FQDN allow-list — it is not on the allow-list, so its Bedrock egress and mining-pool reachability are severed at the network layer. Demo the block from `analytics-worker` (a sanctioned, allow-listed workload) and from `agent-attacker` (now contained) to contrast. `hostPID` + `privileged` (host *process*/root visibility, not network) remain the admission concern in Act 5. (Act 1 is identity, not network posture.)

Resources:
- **ClusterNetworkPolicy `con348-allow-cluster-dns`** (Step 1) — platform-owned DNS allow, Admin tier, all namespaces. Auto Mode serves cluster DNS at the kube-dns service IP `10.100.0.10`. The Admin tier is evaluated before namespace policies and cannot be overridden.
- **NetworkPolicy `default-deny-all`** (Step 2) — namespace default-deny for both ingress and egress.
- **ApplicationNetworkPolicy `allow-sanctioned-egress`** (Step 3) — FQDN egress allow-list; only sanctioned destinations. FQDN rules are allow-only: any domain not listed (every mining pool, whatever IP it resolves to) stays denied by Step 2. The `podSelector` covers both the ordinary workload AND the Nitro sandbox (`app In [analytics-worker, analytics-worker-sandboxed]`). The sandbox reaches Pod Identity through a LOCAL surrogate at the same `169.254.170.23` address, but that egress is still evaluated by the VPC CNI policy — without this rule, default-deny drops it and Pod Identity (and any AWS call) fails inside the sandbox (see RUNBOOK Act 3). Allowed FQDNs over TCP/443: `sts.amazonaws.com`, `sts.us-west-2.amazonaws.com`, `s3.us-west-2.amazonaws.com`, `con348-analytics-config-${ACCOUNT_ID}.s3.us-west-2.amazonaws.com`. Pod Identity credentials come from the EKS Pod Identity endpoint (link-local / sandbox surrogate) at `169.254.170.23/32` over TCP/80.

---

## 03-sandbox-nitro.yaml — Act 3, Nitro Isolated Partitions sandbox

Two Deployments (pre-deployed so you can `kubectl rollout restart` them). RuntimeClass `isolated-sandbox` is an Auto Mode built-in (`kubectl get runtimeclass`; also `confidential-sandbox`).

Resources:
- **ServiceAccount `sandbox`** — mapped by a PLAIN (no-WI) Pod Identity association to the dedicated role `con348-sandbox-worker`, whose identity policy (`sandbox-worker-scoped-policy.json`) grants `s3:GetObject` on the config directly (role-based, no WI condition). This is the explicit Nitro carve-out: WI is unsupported with Nitro Sandbox, so the sandbox carries no SPIFFE ID and reads via its own role — not the identity-gated `con348-analytics-worker`.
- **Deployment `analytics-worker-sandboxed`** — `isolated-sandbox` micro-VM. Uses SA `sandbox`. The `con348-workloads` (aws-cli) image ships curl for the sandbox-only IMDS check in Act 3; SIGNED (Act 4). Idles on `sleep infinity` on purpose — Act 3 probes it live.
- **Deployment `analytics-worker-airgapped`** — `isolated-sandbox` PLUS network-isolated. The annotation `sandbox.amazonaws.com/network-isolated: "true"` boots the micro-VM with NO network interface, NO routes, NO DNS, NO IMDS, and NO Pod Identity — isolation in both directions. `exec`/`logs` still work over the vsock channel, so it can be probed live. Important: the annotation goes on the POD TEMPLATE, not the Deployment. No `serviceAccountName` on purpose, since network isolation strips Pod Identity anyway. Docs: https://docs.aws.amazon.com/eks/latest/userguide/sandboxing-network-isolation.html

---

## 05-admission-native.yaml — Act 5, native admission controls

PSS/PSA + ValidatingAdmissionPolicy (GA) + MutatingAdmissionPolicy. Apply BEFORE the session; the wrap-up re-run depends on this file.

Caveat: VERIFY `MutatingAdmissionPolicy` API version/availability on the EKS version you demo on (it was beta upstream). If unavailable, show VAP only. (Verified GA on EKS 1.37.)

Resources:
- **Namespace `workloads`** — PSS/PSA set to `restricted` for enforce/warn/audit, plus the `con348-demo: "true"` label used by the policy bindings.
- **ValidatingAdmissionPolicy `con348-baseline`** (`failurePolicy: Fail`) — denies, via CEL:
  - privileged containers;
  - images from unapproved registries (must start with `public.ecr.aws/` or contain `.dkr.ecr.`);
  - the Act 4/5 gate: any PRIVATE ECR image must come from the SIGNED repo `con348-workloads`; the unsigned `con348-agent-attacker` repo is rejected. Note this gates on the repository, not on the cryptographic signature itself — true signature verification needs Kyverno/Ratify + AWS Signer, out of scope here;
  - `hostNetwork`;
  - `hostPID` (the attacker's remaining host-namespace gap once `hostNetwork` is dropped).
- **ValidatingAdmissionPolicyBinding `con348-baseline-binding`** — `validationActions: ["Deny"]`, scoped to namespaces labeled `con348-demo: "true"`.
- **MutatingAdmissionPolicy `con348-harden-defaults`** — fixes non-compliant pods instead of rejecting them: a JSONPatch injects pod-level `runAsNonRoot: true` and `seccompProfile.type: RuntimeDefault`.
- **MutatingAdmissionPolicyBinding `con348-harden-defaults-binding`** — binds the MAP to the same `con348-demo` namespace selector.

---

## infra/cluster.yaml — demo cluster (eksctl, EKS Auto Mode)

ClusterConfig for `con348-demo`, region us-west-2, version 1.37, tags `project: con348-reinvent-2026` / `environment: demo`, single NAT gateway, Auto Mode enabled (default node pools: general-purpose + system).

- Create: `eksctl create cluster -f infra/cluster.yaml`
- Delete: `eksctl delete cluster -f infra/cluster.yaml`
- Use: `aws eks update-kubeconfig --name con348-demo --region us-west-2` (account-scoped context — the name is reused across accounts, so don't hand-write ~/.kube/con348-demo). Assume the preview-account role (isengardcli / console) first.

---

## infra/enable-netpol.yaml — network-policy controller toggle

ConfigMap `amazon-vpc-cni` in `kube-system` with `enable-network-policy-controller: "true"`. Applied in pre-flight to enable the Act 2 network policies. (This file had no comments to strip.)

---

## infra/fixme-pod.yaml — Act 5 MutatingAdmissionPolicy demo pod

Pod `fixme` for the MAP "fix, don't reject" beat. It deliberately satisfies the restricted-PSA rules that the MAP does NOT set (container: `allowPrivilegeEscalation: false`, capabilities drop ALL) and OMITS the two the MAP injects (pod: `runAsNonRoot`, `seccompProfile: RuntimeDefault`). Result: the MAP hardens it, restricted PSA then passes, and the pod is admitted. Show the injected fields with:
`kubectl -n workloads apply -f infra/fixme-pod.yaml --dry-run=server -o yaml | grep -A4 securityContext`

---

## infra/signing-config.json — ECR managed signing rule

Not a manifest and unchanged (JSON holds no comments), but relevant to the Act 4/5 story: the signing rule matches ONLY `con348-workloads` (profile `con348_agent`), so the attacker repo is never signed. See `RUNBOOK.md` Act 4.
