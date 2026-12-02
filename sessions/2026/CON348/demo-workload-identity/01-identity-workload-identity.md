# CON348 — Act 1: Workload Identity (~24 min)

Authorization here is decided by *who the workload is* (its SPIFFE workload identity),
not only by *what its IAM role allows*. config-3 layers EKS Workload Identity on top of
Pod Identity: each association still hands out AWS credentials, and WI adds the workload's
SPIFFE identity to the calls it already makes (decorated SigV4 — no application change,
no extra credential to fetch). SigV4 only; no JWT-SVID / X.509 beat in this demo.

The provider and template are created via the CLI (the template from the
`account-provider-default:1` definition — see RUNBOOK pre-flight); this is already done.
Enabling WI on each association is a console action in this file's flow. Keep the ARNs templated and confirm the rendered
SPIFFE IDs live before finalizing any Act-1 IAM JSON.

## Identity model

- **Provider** `con348` → trust domain `con348.${ACCOUNT_ID}.aws.internal`.
- **Template** `$TEMPLATE_NAME` (default `eks-template`; created via the CLI from the
  `account-provider-default:1` definition) → path pattern
  `{aws:RequestedRegion}/eks/{ClusterName}/ns/{Namespace}/sa/{ServiceAccount}`.
- **SPIFFE shape** (account appears only as `${ACCOUNT_ID}`):
  `spiffe://con348.${ACCOUNT_ID}.aws.internal/${AWS_REGION}/eks/con348-demo/ns/workloads/sa/<SA>`.
- Policies match **both** condition keys: `aws:OriginIdentity/Subject` (the workload's SPIFFE
  ID) **and** `aws:OriginIdentity/Issuer` (the provider ARN). A SPIFFE ID is unique only within
  its provider, so both must match.
- The principal in every policy stays the IAM role; WI only adds the condition. So even when
  two workloads assume the same role, only the one carrying the expected SPIFFE ID satisfies
  the policy.

Four workloads in namespace `workloads`:

| SA | Role | WI | SPIFFE Subject |
|----|------|----|----------------|
| `app` | `con348-analytics-worker` | on | `…/ns/workloads/sa/app` |
| `impostor` | `con348-analytics-worker` (**same role**) | on | `…/ns/workloads/sa/impostor` |
| `sandbox` | `con348-sandbox-worker` (own role) | **off** (Nitro carve-out) | none |
| `attacker` | `con348-attacker` (PowerUserAccess) | on | `…/ns/workloads/sa/attacker` |

## Two authorization patterns (the teaching contrast)

**Option A — positive allow-gating (least privilege by identity).** The analytics config
read is granted **solely** by an S3 bucket-policy `Allow` scoped to `app`'s SPIFFE Subject +
Issuer. The shared `con348-analytics-worker` role grants **no** S3 in its identity policy.
So:

- `app` is **allowed** — the bucket-policy Allow matches its identity.
- `impostor`, on the **same role** but carrying `…/sa/impostor`, is **denied** purely because
  nothing allows its identity. No explicit `Deny` is needed; the absence of a matching Allow is
  the denial. This is the headline "same role, different identity, denied" beat.

**Nitro carve-out.** Workload Identity is not supported with Nitro Sandbox, so the `sandbox`
association is **plain** (no `workloadIdentityConfig`) and carries no SPIFFE ID. It reads the
config via its **own** role `con348-sandbox-worker`, whose identity policy grants `s3:GetObject`
directly (role-based, no WI condition). The no-identity sandbox still works because it has its
own role, not the identity-gated one.

**Option B — explicit deny (override a broad allow).** The attacker holds PowerUserAccess,
which already permits S3 and Bedrock; you cannot withhold access by "not allowing." Each must
be explicitly denied for the attacker's identity, both scoped to the attacker's SPIFFE Subject +
Issuer:

- S3 `s3:GetObject` → `Deny` in the bucket policy (`DenyAttackerIdentity`).
- Bedrock `InvokeModel` (and related) → `Deny` in the identity policy `attacker-bedrock-deny.json`.

An explicit `Deny` overrides PowerUserAccess's broad allow.

Why both patterns: Option A is least privilege by identity for the well-behaved workers
(allow only the right identity); Option B is required for the over-permissioned attacker,
because you must override a broad allow with an explicit deny.

## Beat 1 — A credential isn't an identity
```bash
# The agent attacker (Act 0) runs under con348-attacker via Pod Identity.
kubectl -n workloads exec deploy/agent-attacker -- \
  python -c "import boto3;print(boto3.client('sts').get_caller_identity()['Arn'])"
```
The role session alone does not distinguish one workload from another on the same role —
that is what the SPIFFE identity adds.

## Beat 2 — Provider + template (CLI, already done in pre-flight)
```bash
# Created via the CLI in RUNBOOK pre-flight (template from the account-provider-default:1 definition):
#   provider con348  -> trust domain con348.${ACCOUNT_ID}.aws.internal
#   template $TEMPLATE_NAME (default eks-template)
#            -> path {aws:RequestedRegion}/eks/{ClusterName}/ns/{Namespace}/sa/{ServiceAccount}
# The rendered SPIFFE IDs match the shape above. These export lines are still referenced below.
PROVIDER_ARN=arn:aws:iam::${ACCOUNT_ID}:workload-identity-provider/con348
TEMPLATE_NAME=eks-template
TEMPLATE_ARN=arn:aws:iam::${ACCOUNT_ID}:workload-identity-template/${TEMPLATE_NAME}
```

## Beat 3 — Enroll the workloads (Pod Identity associations)
```bash
# Roles (full creation in RUNBOOK.md Act 1):
#   con348-analytics-worker : no inline policy / NO S3 grant (S3 comes from the bucket policy)
#   con348-attacker         : PowerUserAccess + attacker-bedrock-deny.json
#   con348-sandbox-worker   : sandbox-worker-scoped-policy.json
# all with pod-identity-trust.json.

# Create plain Pod Identity associations for app, impostor, attacker (and sandbox) via the CLI,
# then ENABLE workload identity on app/impostor/attacker in the EKS console (aws-cli 2.38.1 has
# no WI flag): cluster con348-demo -> Access -> Pod Identity associations -> open the association
# -> edit Workload identity -> Enable, select provider con348 + template $TEMPLATE_NAME (default eks-template).
# PLAIN association (NO WI) for sandbox -> con348-sandbox-worker stays as-is.
# (If a preview CLI/SDK ships, the equivalent sets workloadIdentityConfig
#  {enabled:true, templateArn:$TEMPLATE_ARN, providerArn:$PROVIDER_ARN} on the association.)

kubectl apply -f 01b-workload-identity-deploy.yaml   # app Deployment + impostor SA/Pod
```

## Beat 4 — Authorize the identity, not just the role
```bash
aws s3api put-bucket-policy --bucket con348-analytics-config-${ACCOUNT_ID} \
  --policy file://<(envsubst '${ACCOUNT_ID} ${AWS_REGION}' < s3-bucket-policy-workload-identity.json)

kubectl -n workloads exec deploy/analytics-worker -- \
  python -c "import boto3;print(boto3.client('s3').get_object(Bucket='con348-analytics-config-${ACCOUNT_ID}',Key='config.json')['Body'].read()[:120])"
kubectl -n workloads exec impostor -- \
  python -c "import boto3;boto3.client('s3').get_object(Bucket='con348-analytics-config-${ACCOUNT_ID}',Key='config.json')" || echo DENIED
```
Expected (all four outcomes):
- `app` → **reads config.json** (bucket-policy Allow on `app`'s identity — Option A).
- `impostor` → **AccessDenied** — same `con348-analytics-worker` role, different SPIFFE identity,
  no matching Allow (no explicit Deny needed — the headline beat).
- `sandbox` → **reads config.json** via `con348-sandbox-worker`'s own role grant (Nitro carve-out).
- `attacker` → **AccessDenied** on S3 (bucket-policy Deny) **and** on Bedrock `InvokeModel`
  (identity-policy Deny), each overriding PowerUserAccess (Option B).

## Prereqs (VERIFY where doc-silent)
- Node role: add `sts:GetTrustBundles` alongside `AmazonEKSWorkerNodePolicy` (RUNBOOK VERIFY).
- Association-creating principal: `iam:PassWorkloadIdentityTemplate` + `iam:PassRole`
  (`iam:PassedToService=eks.amazonaws.com`).
- The demo is SigV4-only, so no `sts:GetWebIdentityToken` permission is needed — the workload's
  SPIFFE identity rides normal AWS calls via decorated SigV4, delivered automatically.
- IMDS hop limit 1 on nodes (RUNBOOK VERIFY) so pods use their own workload identity.
- Fresh Auto Mode build comes up on a ≥ Nov-18-2026 AMI automatically, so the built-in Pod
  Identity agent supports WI.
