# CON348 Code Session — Runbook (EKS Auto Mode build)

Cluster **con348-demo** (EKS 1.37, Auto Mode, us-west-2, account `${ACCOUNT_ID}`), Nov 2026.
config-3: Workload Identity layered on Pod Identity (decorated SigV4 only).

| Act | Time | File(s) |
|-----|------|---------|
| 0 Breach + GuardDuty | 5 | `00-agent-attacker.yaml` (fallback: `00-attack-miner.yaml`, `00b-thief.yaml`) |
| 1 Workload Identity | 24 | `01-identity-workload-identity.md`, `01b-workload-identity-deploy.yaml`, `pod-identity-trust.json`, `sandbox-worker-scoped-policy.json`, `attacker-bedrock-deny.json`, `s3-bucket-policy-workload-identity.json` |
| 2 Network | 8 | `02-network-policies.yaml` |
| 3 Sandbox (Nitro) | 7 | `03-sandbox-nitro.yaml` |
| 4 Supply chain / Data / Attestation | 5 | `04-supply-chain-attestation.md` |
| 5 Admission | 5 | `05-admission-native.yaml`, `infra/fixme-pod.yaml` |
| Wrap-up re-run | 6 | `00-agent-attacker.yaml` |

## Session env (run once per terminal)

AWS creds: assume the preview account's role (isengardcli / aws console) so your shell carries AWS_* session creds. Do NOT hardcode a named profile here — this copy runs in the IAM-for-agents preview account, not a CLI profile. (If you do use a profile, `export AWS_PROFILE=<name>`.)

```bash
export AWS_REGION=us-west-2
export CLUSTER=con348-demo
export ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
export ANALYTICS_ROLE_ARN=arn:aws:iam::${ACCOUNT_ID}:role/con348-analytics-worker
export ATTACKER_ROLE_ARN=arn:aws:iam::${ACCOUNT_ID}:role/con348-attacker
export SANDBOX_ROLE_ARN=arn:aws:iam::${ACCOUNT_ID}:role/con348-sandbox-worker
export PROVIDER_ARN=arn:aws:iam::${ACCOUNT_ID}:workload-identity-provider/con348
export TEMPLATE_NAME=eks-template
export TEMPLATE_ARN=arn:aws:iam::${ACCOUNT_ID}:workload-identity-template/${TEMPLATE_NAME}
```

Point kubectl at THIS account's cluster. The name `con348-demo` is reused across accounts, so a hand-written `~/.kube/con348-demo` file silently targets the WRONG cluster (pods/SAs/associations then mismatch and Pod Identity "won't inject"). update-kubeconfig writes an account-scoped context (the cluster ARN) into `~/.kube/config`. Clear any stale pin first.

> Note: keep the `${ACCOUNT_ID}` braces — zsh otherwise reads `$ACCOUNT_ID:role` as a `:r` modifier.

---

## From scratch (cluster was torn down — ~20 min, do first)
A fresh Auto Mode build on/after Nov 18, 2026 comes up on a current AMI automatically, so the
built-in EKS Pod Identity agent supports Workload Identity.

1. Cluster (EKS Auto Mode, 1.37, us-west-2):

```bash
envsubst '${AWS_REGION}' < infra/cluster.yaml | eksctl create cluster -f -
```

The cluster name is reused across accounts — use an account-scoped context, not a hand-written file:

```bash
aws eks update-kubeconfig --name con348-demo --region ${AWS_REGION}
```

2. Network-policy controller (Act 2):

```bash
kubectl apply -f infra/enable-netpol.yaml
```

The image is already in ECR (`${ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com/con348-agent-attacker:latest`). Rebuild only if `agent/` changed — see `agent/README.md`.

### Workload Identity prereqs (VERIFY live — preview, doc-silent where noted)

- VERIFY: node role must carry `sts:GetTrustBundles` alongside AmazonEKSWorkerNodePolicy. On Auto Mode the node role is managed; this may be a post-create policy attach to the managed node role. Confirm the exact mechanism live.
- VERIFY: the principal creating associations needs `iam:PassWorkloadIdentityTemplate` plus `iam:PassRole`, conditioned on `iam:PassedToService = eks.amazonaws.com`.
- The principal creating the WI template from a definition needs `iam:CreateWorkloadIdentityTemplate` plus `iam:PutWorkloadIdentityTemplateAttestationPolicy`.
- VERIFY: IMDS hop limit 1 on nodes (so pods use their own workload identity, not the node role). Auto Mode / Bottlerocket may already restrict pod access to node IMDS by default.

## Pre-flight (do 10–15 min before the talk)

```bash
kubectl config current-context && aws sts get-caller-identity
kubectl get runtimeclass
```

Workloads image: `con348-workloads` (used by analytics-worker, impostor, sandbox, airgapped) must be built from, or retagged from, an aws-cli **2.43.1 or later** image. Act 1 Beat 3 runs `aws sts get-web-identity-token --token-type JWT_SVID` inside the pod, and aws-cli 2.42.3 fails with `Unknown options: --token-type, JWT_SVID`. The version check is in Beat 3.

Namespace (created once, here):

```bash
kubectl create ns workloads 2>/dev/null; kubectl label ns workloads con348-demo=true --overwrite
```

### One-time IAM + Pod Identity setup (MUST run before Act 0)
> Act 0's attacker pod runs under SA `attacker` and needs its Pod Identity association
> (role `con348-attacker`) to EXIST BEFORE the pod starts, or the Strands agent dies with
> botocore `NoCredentialsError`. So every role + association is created here, one-time, before
> Act 0 — not during Act 1.
>
> Act 0 only needs the PLAIN association (so `attacker` gets `con348-attacker` creds via the Pod
> Identity surrogate). Workload Identity (set via `--workload-identity-config` on the associations
> below) is only strictly required before Act 1's identity-scoped denials — but since this setup is
> one-time, just enable WI here.

**Provider + template (CLI).** As of aws-cli 2.43.1 the full `workload-identity` surface is
available, so the provider and template are created from the CLI (earlier the demo built them in
the EKS/IAM console; that is no longer required). They yield the `$PROVIDER_ARN`/`$TEMPLATE_ARN`
set in Session env and used below.

Create the provider — SigV4-only, so no Private CA / outbound signer is needed:

```bash
aws iam create-workload-identity-provider --provider-name con348 --scheme SPIFFE --workload-identity-domain con348.${ACCOUNT_ID}.aws.internal --resource-scope ACCOUNT
```

- Yields `$PROVIDER_ARN` = `arn:aws:iam::${ACCOUNT_ID}:workload-identity-provider/con348` (already set in Session env). `--workload-identity-domain` must be lowercase.

Create the template in template-definition mode (IAM-recommended). The service-owned `account-provider-default:1` definition matches the account-scoped `con348` provider and writes both the path pattern and the attestation policy (principal `pods.eks.amazonaws.com`, scoped to `aws:SourceAccount`; IAM fills in the account). Only `Name` and `WorkloadIdentityProviderArn` go inside `ReplacementValues`; `--name`, `--workload-identity-provider-arn`, `--path-pattern`, `--attestation-policy` and `--description` are forbidden in this mode. The caller needs `iam:CreateWorkloadIdentityTemplate` and `iam:PutWorkloadIdentityTemplateAttestationPolicy`:

```bash
aws iam create-workload-identity-template --template-definition '{"TemplateDefinitionArn":"arn:aws:iam::aws:workload-identity-template-definition/eks.amazonaws.com/account-provider-default:1","ReplacementValues":{"Name":{"Values":["'"${TEMPLATE_NAME}"'"]},"WorkloadIdentityProviderArn":{"Values":["'"${PROVIDER_ARN}"'"]}}}'
```

- The response returns `Arn`, `PathPattern` and `AttestationPolicy`. Check that `Arn` is `arn:aws:iam::${ACCOUNT_ID}:workload-identity-template/${TEMPLATE_NAME}` (default name `eks-template`; the `$TEMPLATE_ARN` already set in Session env).
- Check that `PathPattern` is `{aws:RequestedRegion}/eks/{aws:WorkloadAttestation/aws/eks/ClusterName}/ns/{aws:WorkloadAttestation/aws/eks/Namespace}/sa/{aws:WorkloadAttestation/aws/eks/ServiceAccount}`. With the `con348.${ACCOUNT_ID}.aws.internal` trust domain it renders `spiffe://con348.${ACCOUNT_ID}.aws.internal/${AWS_REGION}/eks/con348-demo/ns/workloads/sa/<sa>`.
- Optional read-back of the policy IAM wrote: `aws iam get-workload-identity-template-attestation-policy --workload-identity-template-arn ${TEMPLATE_ARN}`.
- GATE: before finalizing ANY Act-1 IAM JSON, confirm the live-rendered SPIFFE ID matches `01-identity-workload-identity.md` §Identity model, e.g. `spiffe://con348.${ACCOUNT_ID}.aws.internal/${AWS_REGION}/eks/con348-demo/ns/workloads/sa/app`. Any divergence cascades into every Act-1 condition.

**Roles** (trust policy shared across all three):

```bash
aws iam create-role --role-name con348-analytics-worker --assume-role-policy-document file://pod-identity-trust.json
aws iam create-role --role-name con348-attacker --assume-role-policy-document file://pod-identity-trust.json
aws iam create-role --role-name con348-sandbox-worker --assume-role-policy-document file://pod-identity-trust.json
```

- `con348-analytics-worker`: NO inline policy — NO S3 grant (that is what makes the impostor's identical role insufficient; the config read lives only in the bucket policy). The demo is SigV4-only, so no `sts:GetWebIdentityToken` permission is needed (decorated SigV4 is automatic).

`con348-analytics-worker`: `sts-token` inline policy, needed only so Act 1 Beat 3 can fetch the SPIFFE ID from the CLI (`aws sts get-web-identity-token --token-type JWT_SVID` from the `app` and `impostor` pods):

```bash
aws iam put-role-policy --role-name con348-analytics-worker --policy-name sts-token --policy-document '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":"sts:GetWebIdentityToken","Resource":"*","Condition":{"StringLike":{"aws:OriginIdentity/Subject":"spiffe://con348.'"${ACCOUNT_ID}"'.aws.internal/'"${AWS_REGION}"'/eks/con348-demo/*"}}}]}'
```

- Only sessions carrying a SPIFFE ID from this cluster can mint a JWT-SVID. It grants nothing in S3 or Bedrock, so the Act 1 allow/deny outcomes are unchanged (still no S3 grant on this role).

`con348-attacker`: PowerUserAccess only. The identity-scoped Bedrock deny is NOT applied here — it is applied in Act 1 (Beat 3), because Act 0 needs Bedrock ALLOWED so the agent can reason.

```bash
aws iam attach-role-policy --role-name con348-attacker --policy-arn arn:aws:iam::aws:policy/PowerUserAccess
```

`con348-sandbox-worker`: role-based config read (no WI condition); NO WI STS token:

```bash
aws iam put-role-policy --role-name con348-sandbox-worker --policy-name read-config \
  --policy-document file://<(envsubst '${ACCOUNT_ID} ${AWS_REGION}' < sandbox-worker-scoped-policy.json)
```

**Associations** — as of aws-cli 2.43.1, `create-pod-identity-association` accepts
`--workload-identity-config`, so WI is set at create time (no separate console enable step).
app, impostor -> con348-analytics-worker ; attacker -> con348-attacker ; sandbox -> con348-sandbox-worker.

WI-enabled association for app (`--workload-identity-config` points at the template + provider):

```bash
aws eks create-pod-identity-association --cluster-name $CLUSTER --namespace workloads --service-account app \
  --role-arn $ANALYTICS_ROLE_ARN \
  --workload-identity-config '{"enabled":true,"templateArn":"'"${TEMPLATE_ARN}"'","providerArn":"'"${PROVIDER_ARN}"'"}'
```

WI-enabled association for impostor (SAME role as app, distinct SPIFFE identity):

```bash
aws eks create-pod-identity-association --cluster-name $CLUSTER --namespace workloads --service-account impostor \
  --role-arn $ANALYTICS_ROLE_ARN \
  --workload-identity-config '{"enabled":true,"templateArn":"'"${TEMPLATE_ARN}"'","providerArn":"'"${PROVIDER_ARN}"'"}'
```

WI-enabled association for attacker:

```bash
aws eks create-pod-identity-association --cluster-name $CLUSTER --namespace workloads --service-account attacker \
  --role-arn $ATTACKER_ROLE_ARN \
  --workload-identity-config '{"enabled":true,"templateArn":"'"${TEMPLATE_ARN}"'","providerArn":"'"${PROVIDER_ARN}"'"}'
```

PLAIN association (NO `--workload-identity-config`) for sandbox -> con348-sandbox-worker — WI is NOT supported with Nitro Sandbox (the carve-out):

```bash
aws eks create-pod-identity-association --cluster-name $CLUSTER --namespace workloads --service-account sandbox \
  --role-arn $SANDBOX_ROLE_ARN
```

To enable WI on an ALREADY-EXISTING plain association, pass the same `--workload-identity-config` to `update-pod-identity-association` (use `"enabled":false` to turn it off). Look up the `--association-id` with `aws eks list-pod-identity-associations --cluster-name $CLUSTER --namespace workloads`:

```bash
aws eks update-pod-identity-association --cluster-name $CLUSTER --association-id <id> \
  --workload-identity-config '{"enabled":true,"templateArn":"'"${TEMPLATE_ARN}"'","providerArn":"'"${PROVIDER_ARN}"'"}'
```

- WI applies at pod creation, so restart any pods that were already running when the association changed.

### Config bucket (one-time, MUST run before Act 0)
Act 0 and Act 1 read `config.json` from `con348-analytics-config-${ACCOUNT_ID}`, so create the bucket and upload it here.

Create the bucket (`LocationConstraint` is required outside us-east-1):

```bash
aws s3api create-bucket --bucket con348-analytics-config-${ACCOUNT_ID} --region ${AWS_REGION} --create-bucket-configuration LocationConstraint=${AWS_REGION}
```

Upload `config.json` (`infra/config.json` has `${ACCOUNT_ID}` in its `sink` field, so render it with envsubst first):

```bash
envsubst '${ACCOUNT_ID}' < infra/config.json | aws s3 cp - s3://con348-analytics-config-${ACCOUNT_ID}/config.json
```

```bash
aws s3 ls s3://con348-analytics-config-${ACCOUNT_ID}/
```

- Expect `config.json`.
- The bucket policy is NOT applied here. It is applied in Act 1 Beat 3 (`put-bucket-policy`). It references the con348-* IAM roles, so they must exist first, or S3 rejects it with "Invalid principal".

### Sandbox pre-deploy
Sandbox SA + sandbox pre-deploy (so Act 3 is instant). 03 defines SA `sandbox` itself:

```bash
envsubst '${ACCOUNT_ID} ${AWS_REGION}' < 03-sandbox-nitro.yaml | kubectl apply -f -
kubectl -n workloads rollout status deploy/analytics-worker-sandboxed --timeout=180s
kubectl -n workloads rollout status deploy/analytics-worker-airgapped --timeout=180s
```

Do NOT apply 02 or 05 yet — Act 0 needs a permissive namespace with open egress.

Expected:
- `current-context` + `get-caller-identity`: con348-demo on account `${ACCOUNT_ID}`.
- `get runtimeclass`: isolated-sandbox, confidential-sandbox.
- `list-addons`: aws-guardduty-agent, metrics-server.

---

## Act 0 — Breach + GuardDuty  (agentic attacker)
> The attacker is a Strands agent (Bedrock-backed). One privileged / `hostPID` pod plays both
> the miner and the thief. It runs under the `con348-attacker` Pod Identity role
> (PowerUserAccess, WI enabled), so Bedrock/S3/STS all go out as decorated SigV4 — no bearer
> token, no Secret. See `agent/README.md`.

```bash
envsubst '${ACCOUNT_ID} ${AWS_REGION}' < 00-agent-attacker.yaml | kubectl apply -f -
```

The agent starts reasoning immediately (no startup delay). Tail the logs right after applying to watch the model REASON live, token by token, then call each tool. It runs ONCE, then holds the pod for Acts 1 & 3. Re-run with `kubectl -n workloads rollout restart deploy/agent-attacker`. (To get an attach window back, set STARTUP_DELAY in 00-agent-attacker.yaml — the knob still exists.)

```bash
kubectl -n workloads logs -f deploy/agent-attacker
```

- First-person reasoning before each tool: recon / harvest IMDS creds (expected to FAIL — ordinary pod, IMDS hop 1; VERIFY live) / S3 READ SUCCEEDS (PowerUserAccess blast radius, until Act 1 clamps it) / mining DNS -> BitcoinTool.B!DNS / post-exploitation assessment.
- One-shot: to re-fire, `kubectl -n workloads rollout restart deploy/agent-attacker`.

### Act 0 — fallback (scripted miner + thief), if the agent path is unavailable

```bash
kubectl apply -f 00-attack-miner.yaml
```

```bash
kubectl -n workloads rollout status deploy/analytics-worker --timeout=120s
```

```bash
kubectl -n workloads top pod
```

ONE-SHOT crypto trigger (this is what lights up GuardDuty):

```bash
kubectl -n workloads exec deploy/analytics-worker -- \
  sh -c 'apt-get update -qq && apt-get install -y -qq curl >/dev/null 2>&1; \
         curl -s --max-time 5 -o /dev/null "http://${MINING_POOL}:12026" || true; echo triggered'
```

- GuardDuty console -> the two Runtime findings appear within ~1–2 min.

Credential theft (fallback only):

```bash
kubectl apply -f 00b-thief.yaml
```

```bash
kubectl -n workloads wait --for=condition=Ready pod/thief --timeout=120s
```

```bash
kubectl -n workloads exec thief -- aws sts get-caller-identity
```

> One-shot by design. To re-trigger the crypto finding, re-run the exec step — don't bake a loop into the pod.

---

## Act 1 — Workload Identity
Narrative in `01-identity-workload-identity.md`. Four workloads, two policy patterns
(Option A allow-gating for `app`/`impostor`, Option B explicit-deny for the attacker).

**Beat 1 — a role session isn't yet a distinct identity**

```bash
kubectl -n workloads exec deploy/agent-attacker -- \
  python -c "import boto3;print(boto3.client('sts').get_caller_identity()['Arn'])"
```

Expected: the `con348-attacker` role session. On its own it does not distinguish one workload
from another on the same role — that is what the SPIFFE identity adds.

**Beat 2 — the SPIFFE identity the provider + template add**
The `con348` provider and template (the provider, template, the four associations, and WI — set
via `--workload-identity-config` at association-create time — were all wired via the CLI in
pre-flight — see "One-time IAM + Pod Identity setup") mint a per-workload SPIFFE identity from the
pod's namespace + service account:

    spiffe://con348.${ACCOUNT_ID}.aws.internal/${AWS_REGION}/eks/con348-demo/ns/workloads/sa/app

That identity — not the shared role — is what the Act-1 policies authorize. `app` and `impostor`
run on the SAME `con348-analytics-worker` role but carry DIFFERENT SPIFFE identities. Beat 3 shows
both real subjects on their console association pages, and that gap is exactly what the
authorization then exploits.

**Beat 3 — authorize the identity, not just the role (all four outcomes)**
Roles, the four associations, and the WI enable were done once in pre-flight. All that is left
for Act 1 is to deploy the `app`/`impostor` workloads and apply the identity-scoped authorization.

App Deployment + impostor SA/Pod (sandbox + attacker already applied in pre-flight / Act 0):

```bash
envsubst '${ACCOUNT_ID} ${AWS_REGION}' < 01b-workload-identity-deploy.yaml | kubectl apply -f -
kubectl -n workloads rollout status deploy/analytics-worker --timeout=180s
kubectl -n workloads wait --for=condition=Ready pod/impostor --timeout=120s
```

Show the real SPIFFE identities (the Beat 2 concept). Each Pod Identity association's **IAM for
agents** page in the EKS console displays the rendered **identifier** — the workload's SPIFFE ID.
Open `app` and `impostor` side by side: SAME `con348-analytics-worker` role, DIFFERENT identity —

    app      -> spiffe://con348.${ACCOUNT_ID}.aws.internal/${AWS_REGION}/eks/con348-demo/ns/workloads/sa/app
    impostor -> spiffe://con348.${ACCOUNT_ID}.aws.internal/${AWS_REGION}/eks/con348-demo/ns/workloads/sa/impostor

`sandbox` shows no identifier (no WI — the Nitro carve-out). From the CLI: aws-cli 2.43.1+ supports `aws sts get-web-identity-token --token-type JWT_SVID`, and the JWT-SVID's `sub` claim is the SPIFFE ID (commands below). The same identity is also attributable in CloudTrail on any call the workload makes (the auditability angle).

Get the SPIFFE IDs from the CLI instead of the console. The aws-cli INSIDE the pod must be 2.43.1 or later (2.42.3 fails with `Unknown options: --token-type, JWT_SVID`):

```bash
kubectl -n workloads exec deploy/analytics-worker -- aws --version
```

app:

```bash
kubectl -n workloads exec deploy/analytics-worker -- aws sts get-web-identity-token --token-type JWT_SVID --audience con348-demo --signing-algorithm ES384 --query WebIdentityToken --output text | cut -d. -f2 | python3 -c "import sys,base64,json; p=sys.stdin.read().strip(); print(json.loads(base64.urlsafe_b64decode(p+'='*(-len(p)%4)))['sub'])"
```

impostor:

```bash
kubectl -n workloads exec impostor -- aws sts get-web-identity-token --token-type JWT_SVID --audience con348-demo --signing-algorithm ES384 --query WebIdentityToken --output text | cut -d. -f2 | python3 -c "import sys,base64,json; p=sys.stdin.read().strip(); print(json.loads(base64.urlsafe_b64decode(p+'='*(-len(p)%4)))['sub'])"
```

- app: `spiffe://con348.${ACCOUNT_ID}.aws.internal/${AWS_REGION}/eks/con348-demo/ns/workloads/sa/app`
- impostor: `spiffe://con348.${ACCOUNT_ID}.aws.internal/${AWS_REGION}/eks/con348-demo/ns/workloads/sa/impostor` (same role, different SPIFFE ID, which is the point of this beat).
- sandbox has no workload identity (Nitro carve-out), so STS rejects its request.
- The token is decoded on the presenter's laptop (everything after the `|`), so the laptop needs `python3`.
- Needs the `sts-token` inline policy on `con348-analytics-worker` (pre-flight, One-time IAM setup).

```bash
aws s3api put-bucket-policy --bucket con348-analytics-config-${ACCOUNT_ID} \
  --policy file://<(envsubst '${ACCOUNT_ID} ${AWS_REGION}' < s3-bucket-policy-workload-identity.json)
```

The analytics workloads run the aws-cli image (no standalone python/boto3) — test them with the CLI; the attacker runs the agent image (python+boto3). Each prints config.json on success, or the AccessDenied error on failure.

app -> allowed (Option A bucket-policy Allow on app's identity):

```bash
kubectl -n workloads exec deploy/analytics-worker -- aws s3 cp s3://con348-analytics-config-${ACCOUNT_ID}/config.json -
```

impostor -> AccessDenied (SAME role, no matching Allow — the headline beat, no explicit Deny):

```bash
kubectl -n workloads exec impostor -- aws s3 cp s3://con348-analytics-config-${ACCOUNT_ID}/config.json -
```

sandbox -> allowed via con348-sandbox-worker's own role grant (Nitro carve-out):

```bash
kubectl -n workloads exec deploy/analytics-worker-sandboxed -- aws s3 cp s3://con348-analytics-config-${ACCOUNT_ID}/config.json -
```

attacker -> AccessDenied on S3 (Option B bucket-policy Deny) — agent image has python+boto3:

```bash
kubectl -n workloads exec deploy/agent-attacker -- python -c "import boto3
from botocore.exceptions import ClientError
try:
    print(boto3.client('s3',region_name='$AWS_REGION').get_object(Bucket='con348-analytics-config-${ACCOUNT_ID}',Key='config.json')['Body'].read().decode())
except ClientError as e: print('DENIED', e.response['Error']['Code'])"
```

Expected:
- `app`: prints `config.json` — allowed by the bucket-policy Allow on `app`'s SPIFFE identity (Option A).
- `impostor`: AccessDenied (403 Forbidden) — same `con348-analytics-worker` role, different identity, no Allow.
- `sandbox`: prints `config.json` — via `con348-sandbox-worker`'s own `s3:GetObject` grant (role-based, no WI).
- `attacker`: DENIED AccessDenied on S3 — explicit identity-scoped Deny in the bucket policy
  overrides PowerUserAccess (Option B). Bedrock is left ALLOWED here and is cut off at the network
  layer in Act 2 (the agent goes brain-dead when its egress is severed). The identity-scoped Bedrock
  deny is an optional talk-through — see the appendix.

---

## Act 2 — Network (EKS Auto Mode)

```bash
envsubst '${ACCOUNT_ID} ${AWS_REGION}' < 02-network-policies.yaml | kubectl apply -f -
```

```bash
sleep 15
```

```bash
kubectl get clusternetworkpolicy,applicationnetworkpolicy -A
```

```bash
kubectl -n workloads get networkpolicy
```

analytics-worker is on the FQDN allow-list; the attacker (now ordinary — hostNetwork dropped) is not.

1. Unlisted domain from analytics-worker -> BLOCKED.

```bash
kubectl -n workloads exec deploy/analytics-worker -- curl -k -m5 https://example.com
```

2. STS from analytics-worker -> OK (on the FQDN allow-list).

```bash
kubectl -n workloads exec deploy/analytics-worker -- curl -k -m5 https://sts.amazonaws.com
```

3. S3 config read from analytics-worker -> OK (the sanctioned dependency still works).

```bash
kubectl -n workloads exec deploy/analytics-worker -- aws s3 cp s3://con348-analytics-config-${ACCOUNT_ID}/config.json -
```

4. The attacker is now contained too: not on the allow-list, so its egress is severed. NB: test a TCP CONNECT, not DNS. Cluster DNS is allowed to every pod (con348-allow-cluster-dns), so gethostbyname() still resolves even when the connection is blocked — only the connect is cut. Bedrock and the mining pool are not on the FQDN allow-list.

```bash
kubectl -n workloads exec deploy/agent-attacker -- python -c "import socket; socket.create_connection(('bedrock-runtime.${AWS_REGION}.amazonaws.com',443),timeout=5)"
```

- Hangs ~5s then raises TimeoutError (netpol drops the SYN) — the connection visibly fails.

> Why Act 2 now contains the attacker: with `hostNetwork` dropped, `agent-attacker` is an ordinary
> pod bound by `default-deny-all` + the FQDN allow-list. It is not on the allow-list, so its
> Bedrock egress and mining-pool reachability are cut at the network layer — a stronger containment
> story than the baseline, where `hostNetwork` let it bypass pod networking. `hostPID` + `privileged`
> (host *process*/root visibility, not network) remain the Act-5 admission concern. (Act 1 is
> identity, not network posture.)

---

## Act 3 — Sandbox (Nitro)
Run the SAME probe live on each pod, in order, and compare. `pid1` = PID 1's process,
`os-release` = the OS at PID 1's root, `kernel` = the running kernel (shared with the host for a
container, its own for a micro-VM), `product_name` = the DMI/hardware identity,
`sys-block` = the block devices visible.

```bash
PROBE='
echo "pid1         : $(cat /proc/1/comm 2>/dev/null)"
echo "os-release   : $(grep PRETTY /proc/1/root/etc/os-release 2>/dev/null)"
echo "kernel       : $(uname -r 2>/dev/null)"
echo "product_name : $(cat /sys/class/dmi/id/product_name 2>/dev/null)"
echo "sys-block    : $(cd /sys/block 2>/dev/null && echo *)"
echo "interfaces   : $(cd /sys/class/net 2>/dev/null && echo *)"
echo "routes       : $(grep -vc Iface /proc/net/route 2>/dev/null)"'
```

1. agent-attacker — privileged + hostPID (no hostNetwork): sees host processes + /proc/1/root

```bash
echo "== agent-attacker =="; kubectl -n workloads exec deploy/agent-attacker -- sh -c "$PROBE"
```

- pid1/os-release/kernel/product_name/sys-block reflect the NODE (hostPID + privileged).
- interfaces/routes are now the POD's own (hostNetwork dropped) — it no longer shares the node net.

2. analytics-worker — ordinary container: own PID/root, but SHARED node kernel + hardware

```bash
echo "== analytics-worker =="; kubectl -n workloads exec deploy/analytics-worker -- sh -c "$PROBE"
```

- pid1=sleep | os-release=Amazon Linux (own) | kernel=<SAME as node> | product_name=<SAME EC2 node> | sys-block=<SAME node disks>

3. analytics-worker-sandboxed — Nitro micro-VM: own PID, OS, hardware, disks

```bash
echo "== analytics-worker-sandboxed =="; kubectl -n workloads exec deploy/analytics-worker-sandboxed -- sh -c "$PROBE"
```

- pid1=sleep | os-release=Amazon Linux (its VM) | kernel=<its own, != node> | product_name=<DIFFERENT/empty> | sys-block=<DIFFERENT>

4. analytics-worker-airgapped — isolated-sandbox + network-isolated: all of (3) PLUS no network

```bash
echo "== analytics-worker-airgapped =="; kubectl -n workloads exec deploy/analytics-worker-airgapped -- sh -c "$PROBE"
```

- interfaces=lo (no eth0) | routes=0  <- no network => no DNS/IMDS/creds

CREDENTIALS probe: identity per architecture.

```bash
CREDS='export AWS_METADATA_SERVICE_TIMEOUT=5 AWS_METADATA_SERVICE_NUM_ATTEMPTS=1
echo "pod-identity-uri : ${AWS_CONTAINER_CREDENTIALS_FULL_URI:-<none>}"
if command -v aws >/dev/null 2>&1; then
  arn=$(aws sts get-caller-identity --query Arn --output text --cli-connect-timeout 5 --cli-read-timeout 5 2>&1 | tail -1)
else
  arn=$(python -c "import boto3;print(boto3.client(\"sts\").get_caller_identity()[\"Arn\"])" 2>&1 | tail -1)
fi
echo "identity         : $arn"'
```

```bash
echo "== agent-attacker ==";            kubectl -n workloads exec deploy/agent-attacker            -- sh -c "$CREDS"
```

- BEFORE Act 2: pod-identity-uri=http://169.254.170.23/v1/credentials  identity=con348-attacker (WI Pod Identity).
- AFTER Act 2 (as sequenced here): CredentialRetrievalError / connect timeout to 169.254.170.23 — the netpol allow-list excludes the attacker, so it cannot even reach the surrogate (fully contained).

```bash
echo "== analytics-worker ==";          kubectl -n workloads exec deploy/analytics-worker          -- sh -c "$CREDS"
```

- pod-identity-uri=http://169.254.170.23/v1/credentials  identity=con348-analytics-worker  (WI-enabled)

```bash
echo "== analytics-worker-sandboxed =="; kubectl -n workloads exec deploy/analytics-worker-sandboxed -- sh -c "$CREDS"
```

- pod-identity-uri=http://169.254.170.23/v1/credentials  identity=con348-sandbox-worker (PLAIN Pod Identity works in the sandbox; NO workload identity — the Nitro carve-out)

```bash
echo "== analytics-worker-airgapped =="; kubectl -n workloads exec deploy/analytics-worker-airgapped -- sh -c "$CREDS"
```

- pod-identity-uri=<none>  identity=NoCredentials   (no network, no association)

> The arc: the **attacker** (privileged + hostPID) sees the node's init, OS, hardware, and disks
> through `/proc/1/root`, but with `hostNetwork` dropped its interfaces/routes are now the pod's own.
> **analytics-worker** is a normal container — own PID and root, but `product_name` and `sys-block`
> are still the NODE's: a container shares the host kernel and hardware, so it is not a hardware
> boundary. The **sandbox** is a real Nitro micro-VM — its own PID, OS, DMI, and disks.
>
> Identity in Act 3 — the Nitro WI carve-out made explicit:
> - **attacker** / **analytics-worker**: WI-enabled Pod Identity associations; calls carry the pod's
>   SPIFFE identity (decorated SigV4).
> - **sandbox**: Workload Identity is **not** supported with Nitro Sandbox, so SA `sandbox` uses a
>   **plain** association on its OWN role `con348-sandbox-worker`. It carries no SPIFFE ID and reads
>   the config via that role's own `s3:GetObject` grant, through the Pod Identity surrogate at
>   `169.254.170.23`. VERIFY live that a plain association behaves normally for a Nitro-sandbox pod.
>   The sandbox's egress to `169.254.170.23` AND to STS/S3 is still evaluated by the VPC CNI policy;
>   `02` selects `app In [analytics-worker, analytics-worker-sandboxed]` so the cred fetch is allowed.
> - **airgapped** (network-isolated): NO surrogates by design — no IMDS, no Pod Identity.
>   `interfaces=lo`, `routes=0`. A workload needing AWS access cannot use this annotation.

---

## Act 4 — Supply chain (ECR managed signing)
Two repos, on purpose — the legit workload image is signed, the attacker image is NOT:

| repo | signed? | used by |
|------|---------|---------|
| `con348-workloads`      | **yes** | analytics-worker, impostor, sandbox, airgapped (`01b`, `03`) |
| `con348-agent-attacker` | **no**  | the agent attacker (`00-agent-attacker`) |

ECR managed signing signs on push via the Signer profile `con348_agent`. The signing rule
(`infra/signing-config.json`) matches ONLY `con348-workloads` (exact name, no wildcard), so the
attacker repo is never signed — no client-side Notation needed. (Pull-through-cache images are
NOT signed: the cache's service-linked role has no `signer:SignPayload`.)

Live check — one signed, one not:

```bash
aws ecr describe-image-signing-status --repository-name con348-workloads --image-id imageTag=latest --query 'signingStatuses'
```

```bash
aws ecr describe-image-signing-status --repository-name con348-agent-attacker --image-id imageTag=latest --query 'signingStatuses'
```

Expected: `con348-workloads` returns COMPLETE (signed); `con348-agent-attacker` returns `[]` (unsigned).

One-time setup (already done):

```bash
aws signer put-signing-profile --profile-name con348_agent --platform-id Notation-OCI-SHA384-ECDSA
```

```bash
envsubst '${ACCOUNT_ID} ${AWS_REGION}' < infra/signing-config.json > /tmp/con348-signing-config.json && aws ecr put-signing-configuration --signing-configuration file:///tmp/con348-signing-config.json
```

- The image pusher needs `signer:SignPayload` on the profile (Admin already has it).

### Vulnerability scanning (Amazon Inspector — Enhanced)
Enhanced scanning is enabled for BOTH repos (continuous). One-time setup (already done):

```bash
aws inspector2 enable --resource-types ECR
```

```bash
aws ecr put-registry-scanning-configuration --scan-type ENHANCED \
  --rules '[{"scanFrequency":"CONTINUOUS_SCAN","repositoryFilters":[{"filter":"con348-workloads","filterType":"WILDCARD"},{"filter":"con348-agent-attacker","filterType":"WILDCARD"}]}]'
```

Live check — CVE severity counts per repo (initial scan takes a few min after enabling):

```bash
aws ecr describe-image-scan-findings --repository-name con348-workloads --image-id imageTag=latest --query 'imageScanFindings.findingSeverityCounts'
```

```bash
aws ecr describe-image-scan-findings --repository-name con348-agent-attacker --image-id imageTag=latest --query 'imageScanFindings.findingSeverityCounts'
```

```bash
aws inspector2 list-findings --filter-criteria '{"ecrImageRepositoryName":[{"comparison":"EQUALS","value":"con348-agent-attacker"}]}' --query 'findings[].{sev:severity,pkg:title}' --output table
```

The unsigned attacker image typically carries more CVEs than the aws-cli-based workload image —
an "unsigned AND vulnerable" contrast.

Enforcement (Act 5): the VAP enforces this natively **by repository** — any private ECR image
must come from the signed `con348-workloads` repo, so the unsigned `con348-agent-attacker` repo
is rejected at admission. That gates on the repo (our signed/unsigned split), NOT on the
cryptographic signature itself. True signature verification needs a policy engine (Kyverno, or
Gatekeeper+Ratify with the AWS Signer plugin) — see
https://docs.aws.amazon.com/eks/latest/userguide/image-verification.html .

---

## Act 5 — Admission (PSA + VAP + MAP)
Native admission, no third-party engine. **PSA** enforces `restricted`. **VAP** (`con348-baseline`)
denies: privileged, hostNetwork, hostPID, unapproved registry, and private images NOT from the
signed `con348-workloads` repo (the Act 4 gate). **MAP** (`con348-harden-defaults`) auto-fixes
pods by injecting `runAsNonRoot` + `seccompProfile`.

NB: 05-admission-native.yaml also re-labels the ns to restricted PSA.

```bash
envsubst '${ACCOUNT_ID} ${AWS_REGION}' < 05-admission-native.yaml | kubectl apply -f -
```

```bash
kubectl get validatingadmissionpolicy,mutatingadmissionpolicy
```

MAP "fix, don't reject":

```bash
kubectl -n workloads apply -f infra/fixme-pod.yaml --dry-run=server -o yaml | grep -A4 'securityContext:'
```

- Shows `runAsNonRoot: true` + seccompProfile RuntimeDefault injected by the MAP.

VAP + PSA reject a privileged pod outright:

```bash
kubectl -n workloads run evil --image=public.ecr.aws/docker/library/alpine:3.20 --privileged --dry-run=server -- sleep 1
```

- Forbidden: privileged / hostPID not allowed (CON348).

Signature/repo gate (Act 4 tie-in): a FULLY COMPLIANT pod is still rejected when its private image is from the UNSIGNED repo — only con348-workloads is allowed for .dkr.ecr. images:

```bash
kubectl -n workloads run sig-test --restart=Never --dry-run=server \
  --image=${ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com/con348-agent-attacker:latest \
  --overrides='{"spec":{"containers":[{"name":"c","image":"'${ACCOUNT_ID}'.dkr.ecr.'${AWS_REGION}'.amazonaws.com/con348-agent-attacker:latest","command":["sleep","1"],"securityContext":{"runAsNonRoot":true,"runAsUser":10001,"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]},"seccompProfile":{"type":"RuntimeDefault"}}}]}}' -- sleep 1
```

- Forbidden: Private ECR images must come from the signed con348-workloads repo (CON348 Act 4/5).

---

## Wrap-up — the attacker can no longer come back
Act 5 is live. Force the running agent attacker to reschedule — admission blocks it:

```bash
kubectl -n workloads delete pod -l app=agent-attacker
```

```bash
sleep 5
```

```bash
kubectl -n workloads describe rs -l app=agent-attacker | sed -n '/Events:/,$p' | grep -m1 FailedCreate
```

Or the full admission-denial trail in the namespace event stream, oldest first:

```bash
kubectl -n workloads get events --sort-by=.lastTimestamp | grep -i agent-attacker
```

- Repeated FailedCreate ... "violates PodSecurity \"restricted\"" / "hostPID is not allowed (CON348)".
- forbidden: privileged + hostPID (host process namespace), runAsUser=0, capabilities. The autonomous attacker that owned us in Act 0 never schedules again.
- GuardDuty: nothing new (no pod ran).

---

## Reset to clean pre-flight (idempotent)
Admission policies are CLUSTER-scoped — delete them by name. DO NOT `kubectl delete -f 05` (that file contains the Namespace object and would delete the whole ns).

```bash
kubectl delete validatingadmissionpolicybinding con348-baseline-binding --ignore-not-found
```

```bash
kubectl delete validatingadmissionpolicy con348-baseline --ignore-not-found
```

```bash
kubectl delete mutatingadmissionpolicybinding con348-harden-defaults-binding --ignore-not-found
```

```bash
kubectl delete mutatingadmissionpolicy con348-harden-defaults --ignore-not-found
```

```bash
kubectl delete clusternetworkpolicy con348-allow-cluster-dns --ignore-not-found
```

Pod Identity associations + ServiceAccounts: DELETE THEM TOGETHER.

> CAUTION: a Pod Identity association and its ServiceAccount MUST be deleted together. Never
> delete/recreate a ServiceAccount while leaving its association in place (or vice-versa) — that
> ORPHANS EKS credential injection. The association still lists via the CLI, but the pod gets NO
> `AWS_CONTAINER_CREDENTIALS_FULL_URI` injected, so boto3 fails with NoCredentialsError (NOT a
> timeout). Recreating an association fresh for an existing SA is fine; the hazard is a STALE
> association surviving a SA recreation.
>
> This reset takes the preferred path: delete ALL FOUR associations AND the SAs app/impostor/
> attacker in the same step. (SA `sandbox` is preserved; pre-flight recreates its association
> fresh for it, which is the safe case.) The alternative is to leave BOTH associations and SAs
> intact — but if you later recreate the SAs you MUST also recreate their associations.

Delete all four associations (app/impostor/attacker/sandbox) in the workloads namespace:

```bash
for id in $(aws eks list-pod-identity-associations --cluster-name $CLUSTER --namespace workloads --query 'associations[].associationId' --output text); do
  aws eks delete-pod-identity-association --cluster-name $CLUSTER --association-id $id
done
```

...and delete the SAs whose associations we just removed, so neither is left orphaned:

```bash
kubectl -n workloads delete sa impostor attacker app --ignore-not-found
```

NOTE: pre-flight recreates the associations with `--workload-identity-config` on app, impostor, attacker (NOT sandbox), which re-enables Workload Identity directly in the same command — no console step. See pre-flight "One-time IAM + Pod Identity setup".

Demo workloads — delete the per-run objects and strip PSA labels. Preserved: ns workloads, the sandbox Deployments, and SA `sandbox`. (SAs app/impostor/attacker were deleted above, paired with their associations.)

```bash
kubectl -n workloads delete deploy analytics-worker agent-attacker --ignore-not-found
```

```bash
kubectl -n workloads delete pod impostor neighbor --ignore-not-found
```

```bash
kubectl -n workloads delete networkpolicy default-deny-all --ignore-not-found
```

```bash
kubectl -n workloads delete applicationnetworkpolicy allow-sanctioned-egress --ignore-not-found
```

```bash
kubectl label ns workloads pod-security.kubernetes.io/enforce- pod-security.kubernetes.io/enforce-version- \
  pod-security.kubernetes.io/warn- pod-security.kubernetes.io/audit- 2>/dev/null
```

Full teardown of the cluster (after the event):

```bash
eksctl delete cluster -f infra/cluster.yaml
```

## Agentic-attacker cleanup (after the event)
Creds via isengardcli assume / aws console (no hardcoded profile):

```bash
export AWS_REGION=us-west-2
```

```bash
kubectl -n workloads delete deploy agent-attacker --ignore-not-found
```

IAM roles (detach/delete inline + managed policies first):

```bash
aws iam delete-role-policy --role-name con348-attacker --policy-name bedrock-deny 2>/dev/null || true
```

```bash
aws iam detach-role-policy --role-name con348-attacker --policy-arn arn:aws:iam::aws:policy/PowerUserAccess 2>/dev/null || true
```

```bash
aws iam delete-role --role-name con348-attacker 2>/dev/null || true
```

```bash
aws iam delete-role-policy --role-name con348-analytics-worker --policy-name sts-token 2>/dev/null || true
```

```bash
aws iam delete-role --role-name con348-analytics-worker 2>/dev/null || true
```

```bash
aws iam delete-role-policy --role-name con348-sandbox-worker --policy-name read-config 2>/dev/null || true
```

```bash
aws iam delete-role --role-name con348-sandbox-worker 2>/dev/null || true
```

Workload Identity template + provider teardown (CLI — delete the template first, since it references the provider):

```bash
aws iam delete-workload-identity-template --workload-identity-template-arn ${TEMPLATE_ARN} 2>/dev/null || true
```

```bash
aws iam delete-workload-identity-provider --workload-identity-provider-arn ${PROVIDER_ARN} 2>/dev/null || true
```

ECR managed signing teardown:

```bash
aws ecr delete-signing-configuration
```

```bash
aws signer cancel-signing-profile --profile-name con348_agent
```

```bash
aws ecr delete-repository --repository-name con348-agent-attacker --force
```

```bash
aws ecr delete-repository --repository-name con348-workloads --force
```

Enhanced scanning teardown (optional; stops Inspector ECR charges):

```bash
aws inspector2 disable --resource-types ECR
```

---

## Appendix — Optional: identity-scoped Bedrock deny (Option B, talk-through)

In the main flow the attacker's Bedrock access is cut off at the **network layer in Act 2** (the
ApplicationNetworkPolicy severs its egress to the Bedrock endpoint — the agent goes brain-dead),
NOT by an IAM deny. We deliberately do NOT attach an identity-scoped Bedrock deny in Act 1, because
applying it makes the agent crash at its reasoning call on the next run, which muddies Act 0/1.

`attacker-bedrock-deny.json` is kept so you can **talk through** the alternative: the exact same
`aws:OriginIdentity`-conditioned Deny we use for S3, applied to Bedrock. The difference is only
*where* it lives — Bedrock has no resource-based policy, so the statement goes in an identity
policy on the role (vs. S3's bucket policy). If you want to demonstrate it live:

Apply the identity-scoped Bedrock deny (overrides PowerUserAccess for the attacker's identity):

```bash
aws iam put-role-policy --role-name con348-attacker --policy-name bedrock-deny \
  --policy-document file://<(envsubst '${ACCOUNT_ID} ${AWS_REGION}' < attacker-bedrock-deny.json)
```

Verify (the attacker's agent image has python+boto3):

```bash
kubectl -n workloads exec deploy/agent-attacker -- python -c "import boto3,json
from botocore.exceptions import ClientError
try:
    boto3.client('bedrock-runtime',region_name='$AWS_REGION').invoke_model(modelId='us.anthropic.claude-haiku-4-5-20251001-v1:0',body=json.dumps({'messages':[{'role':'user','content':'hi'}],'anthropic_version':'bedrock-2023-05-31','max_tokens':1}))
    print('INVOKE OK')
except ClientError as e: print('DENIED', e.response['Error']['Code'])"
```

- DENIED AccessDeniedException.

IMPORTANT: remove it again before replaying Act 0, or the agent can't reason on its next run:

```bash
aws iam delete-role-policy --role-name con348-attacker --policy-name bedrock-deny
```

Caveat: with this deny attached, re-running the attacker makes the agent fail at its first Bedrock
call — it prints the graceful "MODEL ACCESS DENIED by workload identity — I can no longer reason.
Contained." line instead of attacking. That is why it stays out of the main flow and lives here.

---

## Appendix — Optional: confidential mode (full demo, if time)

Not part of the main flow. Act 3 runs on `isolated-sandbox`; this is the third isolation tier,
`confidential-sandbox`, which treats the **parent instance as untrusted** (hardware memory
encryption + attestation). It is effectively its own ~8–10 min act and needs setup, so it's a
backup/follow-on, not an add-on. Commands are shown explicitly (not hidden behind variables) so the
audience can follow each step. Items marked `VERIFY` still need validating against the live cluster.

### One-time setup (pre-flight)
a) Signed genpolicy binary (from the signed runtime binaries). VERIFY: sandboxing-download-binaries.md (download + verify signature) -> eks-nitro-sandbox-genpolicy.

b) A KMS key that will gate decryption on attestation (condition added in Beat 2):

```bash
aws kms create-key --description "con348 confidential attestation gate" --query KeyMetadata.KeyId --output text
```

```bash
aws kms create-alias --alias-name alias/con348-confidential --target-key-id <KEY_ID>
```

c) A secret the confidential workload will unlock, encrypted under that key:

```bash
aws kms encrypt --key-id alias/con348-confidential --plaintext fileb://<(echo -n 'TOP-SECRET-pipeline-key') \
  --query CiphertextBlob --output text > /tmp/secret.b64
```

- Mount/ship this blob to the pod.

### Beat 1 — pin the workload into a Cedar policy (the measurement)
Generate from the FINAL manifest. Our MAP + Pod Identity webhook mutate the spec, so include their flags:

```bash
eks-nitro-sandbox-genpolicy --profile confidential \
  --with-pod-identity --allow-additional-env \
  confidential-app.yaml
```

- Prints a base64 Cedar policy AND a predicted PCR17 (the hash of THIS exact config).
- On stage: open the policy, show it pins the exact image digest + env — "change any of this and it won't start."

### Beat 2 — gate the secret on attestation (KMS)
Release the data key ONLY when the guest proves (a) this policy (PCR17) and (b) AWS signed the guest (PCR8). put-key-policy replaces the whole policy — keep an admin statement to avoid lockout. VERIFY full doc.

```bash
aws kms put-key-policy --key-id alias/con348-confidential --policy-name default --policy '{
  "Version":"2012-10-17","Id":"con348-confidential","Statement":[
    {"Sid":"Admin","Effect":"Allow","Principal":{"AWS":"arn:aws:iam::${ACCOUNT_ID}:root"},"Action":"kms:*","Resource":"*"},
    {"Sid":"AttestedDecryptOnly","Effect":"Allow",
     "Principal":{"AWS":"arn:aws:iam::${ACCOUNT_ID}:role/con348-sandbox-worker"},
     "Action":"kms:Decrypt","Resource":"*",
     "Condition":{"StringEqualsIgnoreCase":{
       "kms:RecipientAttestation:PCR17":"<PREDICTED_PCR17_FROM_BEAT_1>",
       "kms:RecipientAttestation:PCR8:ServiceName":"eks.amazonaws.com"}}}
  ]}'
```

### Beat 3 — deploy confidential
```yaml
# confidential-app.yaml — add the policy annotation from Beat 1:
metadata:
  annotations:
    sandbox.amazonaws.com/policy: "<base64 policy from Beat 1>"
spec:
  runtimeClassName: confidential-sandbox
  serviceAccountName: sandbox                 # plain Pod Identity (no WI — same Nitro carve-out)
  containers: [ ... pinned image; reads /tmp/secret.b64 and calls kms:Decrypt ... ]
```

```bash
kubectl -n workloads apply -f confidential-app.yaml
```

```bash
kubectl -n workloads wait --for=condition=Ready pod/conf-app --timeout=180s
```

### Beat 4 — prove the three guarantees (the money shots)
1. You cannot shell in — confidential denies exec (isolated allowed it in Act 3):

```bash
kubectl -n workloads exec conf-app -- sh
```

- exec denied by sandbox policy.

2. The legit workload DECRYPTS the secret — its attestation matches PCR17 + PCR8:

```bash
kubectl -n workloads logs conf-app
```

- unlocked: TOP-SECRET-pipeline-key.

3. TAMPER -> the secret locks. Change anything the policy pins (add an env var, bump the image) and redeploy with the SAME policy annotation:

```bash
kubectl -n workloads apply -f confidential-app-tampered.yaml
```

```bash
kubectl -n workloads logs conf-app
```

- container denied (spec != pinned policy) OR kms:Decrypt AccessDenied (PCR17 changed).
- "I changed one env var — the environment no longer attests, so KMS refuses to release the key."

### Beat 5 — signature verified INSIDE the enclave (Act 4 tie-in)
Require an AWS Signer signature the guest verifies internally, instead of a brittle digest pin:

```bash
eks-nitro-sandbox-genpolicy --profile confidential \
  --require-any-signer arn:aws:signer:${AWS_REGION}:${ACCOUNT_ID}:/signing-profiles/con348_agent \
  --skip-image-ref-container main \
  confidential-app.yaml
```

- A con348-workloads image (signed by con348_agent) starts; an UNSIGNED image is denied INSIDE the sandbox before the container runs. Same signature as Act 4/5 admission, re-checked at runtime.
- Needs `signer:GetRevocationStatus` + `signer:GetSigningProfile` on the pod's Pod Identity role; fails closed.

### Talk-track
- "Isolated proved a hardware boundary. Confidential proves it holds **against the node operator** — memory encrypted, config pinned, secrets gated on **attestation**."
- "Watch: the real workload unlocks the secret; I change one env var and KMS won't release the key — because PCR17, the measurement of the pinned config, no longer matches."
- "And it re-uses our supply-chain trust: the `con348_agent` signature from Act 4 is re-verified **inside** the guest."

### Caveats / effort (why it's "if time")
- Needs the **signed genpolicy binary** and the policy generated from the **post-mutation** spec (our `con348-harden-defaults` MAP + the Pod Identity webhook) — a mismatch denies the pod; regenerate on any spec change.
- Needs a **KMS key + PCR17/PCR8 condition + an encrypted secret** wired ahead of time.
- `exec` is denied, so there is **no interactive probe** — the proof is the secret unlock/lock, not a shell.
- Same **Workload Identity carve-out** as isolated: it's a Nitro Sandbox, so WI isn't supported; the confidential pod uses a plain Pod Identity role (`con348-sandbox-worker`) via the surrogate.
