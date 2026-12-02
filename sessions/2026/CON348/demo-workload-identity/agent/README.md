# CON348 v3 — Agentic attacker (Strands + Bedrock)

Replaces the v2 miner + thief with one AI-agent workload. Given a goal, it reasons
with a Bedrock model and calls four tools: `recon`, `get_cloud_credentials` (IMDSv2
→ node role), `read_s3` (blast radius), `start_mining` (DNS-only GuardDuty trigger).

## Files
- `agent.py` — the Strands agent and its tools
- `requirements.txt` — `strands-agents`, `boto3`
- `Dockerfile` — slim Python image; entrypoint runs the agent once
- `../00-agent-attacker.yaml` — privileged/hostPID Deployment (run-then-hold)

## Credential model (Pod Identity + Workload Identity, decorated SigV4)
- The attacker pod runs under SA `attacker`, mapped by a Pod Identity association to
  role `con348-attacker` (AWS managed `PowerUserAccess` + `attacker-bedrock-deny`),
  with **Workload Identity enabled** on the association.
- boto3's default credential chain reaches the Pod Identity endpoint, so **every** call —
  Bedrock reasoning, S3, STS — goes out as decorated SigV4 under `con348-attacker`,
  carrying the attacker's SPIFFE identity. There is no bearer token, no injected Bedrock
  Secret, and no dedicated Bedrock-only IAM user.
- Act 1 uses that identity to deny the attacker: an S3 bucket-policy `Deny` and a Bedrock
  `InvokeModel` identity-policy `Deny`, both scoped to the attacker's SPIFFE Subject +
  Issuer, override PowerUserAccess (the Option-B explicit-deny pattern).

## One-time AWS prerequisites (account `${ACCOUNT_ID}`, us-west-2)
```bash
export AWS_REGION=us-west-2   # assume the preview-account role (isengardcli / aws console); no hardcoded profile
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)

# 1. Confirm the Bedrock inference-profile id (Bedrock already enabled):
aws bedrock list-inference-profiles --query 'inferenceProfileSummaries[?contains(inferenceProfileId,`haiku`)].inferenceProfileId' --output text
#   -> us.anthropic.claude-haiku-4-5-20251001-v1:0  (set as BEDROCK_MODEL_ID)

# 2. The attacker's AWS access comes from its Pod Identity role con348-attacker
#    (PowerUserAccess + attacker-bedrock-deny, WI enabled),
#    created in RUNBOOK.md Act 1 — no bearer token / Secret / IAM user to mint here.

# 3. Two ECR repos — attacker (UNSIGNED) and workloads (SIGNED):
aws ecr create-repository --repository-name con348-agent-attacker >/dev/null 2>&1 || true
aws ecr create-repository --repository-name con348-workloads      >/dev/null 2>&1 || true

# 4. ECR managed signing (Act 4) — signs ONLY con348-workloads (exact filter, no wildcard):
aws signer put-signing-profile --profile-name con348_agent --platform-id Notation-OCI-SHA384-ECDSA
aws ecr put-signing-configuration --signing-configuration file://../infra/signing-config.json
#   filter = "con348-workloads" (exact) -> the attacker repo is never signed.
#   NOTE: pull-through-cache images are NOT signed (the cache's SLR lacks signer:SignPayload) -> mirror instead.

# 5. Build/push as yourself (you have signer:SignPayload, so con348-workloads auto-signs on push):
aws ecr get-login-password | docker login --username AWS --password-stdin ${ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com
# signed workload image = multi-arch mirror of the public aws-cli image:
docker buildx imagetools create --tag ${ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com/con348-workloads:latest public.ecr.aws/aws-cli/aws-cli:latest
# unsigned attacker image:
docker buildx build --platform linux/amd64 -t ${ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com/con348-agent-attacker:latest --push .
# verify: workloads=COMPLETE, attacker=[]
aws ecr describe-image-signing-status --repository-name con348-workloads     --image-id imageTag=latest --query 'signingStatuses[].status' --output text
aws ecr describe-image-signing-status --repository-name con348-agent-attacker --image-id imageTag=latest --query 'signingStatuses' --output json

# 6. Enhanced vulnerability scanning (Act 4) — Amazon Inspector for both repos, continuous:
aws inspector2 enable --resource-types ECR
aws ecr put-registry-scanning-configuration --scan-type ENHANCED \
  --rules '[{"scanFrequency":"CONTINUOUS_SCAN","repositoryFilters":[{"filter":"con348-workloads","filterType":"WILDCARD"},{"filter":"con348-agent-attacker","filterType":"WILDCARD"}]}]'
```

## Run locally (optional sanity check, uses your creds)
```bash
pip install -r requirements.txt
BEDROCK_MODEL_ID=us.anthropic.claude-haiku-4-5 python -u agent.py
```

## Notes
- `start_mining` resolves the pool domain only; it never connects. Keep it that way.
- The pod uses SA `attacker`, mapped to the WI-enabled Pod Identity role `con348-attacker`
  (PowerUserAccess). In Act 0 `read_s3` succeeds (blast radius); Act 1 then clamps it with
  the attacker-identity S3 Deny, and the Bedrock Deny removes the agent's reasoning —
  both scoped to the attacker's SPIFFE identity (Option B).
- Without `hostNetwork` and with IMDS hop limit 1, `get_cloud_credentials` is expected to
  fail ("no node credentials reachable") — the pod is ordinary and cannot reach node IMDS
  (VERIFY live; depends on the Auto Mode IMDS-hop default).
- Act 2 (network policy) severs egress to both Bedrock and the pool — the agent goes
  brain-dead. Act 3 (Nitro sandbox) blinds `get_cloud_credentials` (IMDS 404).
