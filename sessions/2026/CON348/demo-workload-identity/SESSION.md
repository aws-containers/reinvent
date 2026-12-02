# CON348 Session commands
Commands extracted from RUNBOOK.md; see RUNBOOK.md for the explanations and expected output.

# CON348 Code Session — Runbook (EKS Auto Mode build)

## Session env (run once per terminal)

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

## From scratch (cluster was torn down — ~20 min, do first)

```bash
envsubst '${AWS_REGION}' < infra/cluster.yaml | eksctl create cluster -f -
```

```bash
aws eks update-kubeconfig --name con348-demo --region ${AWS_REGION}
```

```bash
kubectl apply -f infra/enable-netpol.yaml
```

## Pre-flight (do 10–15 min before the talk)

```bash
kubectl config current-context && aws sts get-caller-identity
kubectl get runtimeclass
```

```bash
kubectl create ns workloads 2>/dev/null; kubectl label ns workloads con348-demo=true --overwrite
```

### One-time IAM + Pod Identity setup (MUST run before Act 0)

```bash
aws iam create-workload-identity-provider --provider-name con348 --scheme SPIFFE --workload-identity-domain con348.${ACCOUNT_ID}.aws.internal --resource-scope ACCOUNT
```

```bash
aws iam create-workload-identity-template --template-definition '{"TemplateDefinitionArn":"arn:aws:iam::aws:workload-identity-template-definition/eks.amazonaws.com/account-provider-default:1","ReplacementValues":{"Name":{"Values":["'"${TEMPLATE_NAME}"'"]},"WorkloadIdentityProviderArn":{"Values":["'"${PROVIDER_ARN}"'"]}}}'
```

```bash
aws iam create-role --role-name con348-analytics-worker --assume-role-policy-document file://pod-identity-trust.json
aws iam create-role --role-name con348-attacker --assume-role-policy-document file://pod-identity-trust.json
aws iam create-role --role-name con348-sandbox-worker --assume-role-policy-document file://pod-identity-trust.json
```

```bash
aws iam put-role-policy --role-name con348-analytics-worker --policy-name sts-token --policy-document '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":"sts:GetWebIdentityToken","Resource":"*","Condition":{"StringLike":{"aws:OriginIdentity/Subject":"spiffe://con348.'"${ACCOUNT_ID}"'.aws.internal/'"${AWS_REGION}"'/eks/con348-demo/*"}}}]}'
```

```bash
aws iam attach-role-policy --role-name con348-attacker --policy-arn arn:aws:iam::aws:policy/PowerUserAccess
```

```bash
aws iam put-role-policy --role-name con348-sandbox-worker --policy-name read-config \
  --policy-document file://<(envsubst '${ACCOUNT_ID} ${AWS_REGION}' < sandbox-worker-scoped-policy.json)
```

```bash
aws eks create-pod-identity-association --cluster-name $CLUSTER --namespace workloads --service-account app \
  --role-arn $ANALYTICS_ROLE_ARN \
  --workload-identity-config '{"enabled":true,"templateArn":"'"${TEMPLATE_ARN}"'","providerArn":"'"${PROVIDER_ARN}"'"}'
```

```bash
aws eks create-pod-identity-association --cluster-name $CLUSTER --namespace workloads --service-account impostor \
  --role-arn $ANALYTICS_ROLE_ARN \
  --workload-identity-config '{"enabled":true,"templateArn":"'"${TEMPLATE_ARN}"'","providerArn":"'"${PROVIDER_ARN}"'"}'
```

```bash
aws eks create-pod-identity-association --cluster-name $CLUSTER --namespace workloads --service-account attacker \
  --role-arn $ATTACKER_ROLE_ARN \
  --workload-identity-config '{"enabled":true,"templateArn":"'"${TEMPLATE_ARN}"'","providerArn":"'"${PROVIDER_ARN}"'"}'
```

```bash
aws eks create-pod-identity-association --cluster-name $CLUSTER --namespace workloads --service-account sandbox \
  --role-arn $SANDBOX_ROLE_ARN
```

```bash
aws eks update-pod-identity-association --cluster-name $CLUSTER --association-id <id> \
  --workload-identity-config '{"enabled":true,"templateArn":"'"${TEMPLATE_ARN}"'","providerArn":"'"${PROVIDER_ARN}"'"}'
```

### Config bucket (one-time, MUST run before Act 0)

```bash
aws s3api create-bucket --bucket con348-analytics-config-${ACCOUNT_ID} --region ${AWS_REGION} --create-bucket-configuration LocationConstraint=${AWS_REGION}
```

```bash
envsubst '${ACCOUNT_ID}' < infra/config.json | aws s3 cp - s3://con348-analytics-config-${ACCOUNT_ID}/config.json
```

```bash
aws s3 ls s3://con348-analytics-config-${ACCOUNT_ID}/
```

### Sandbox pre-deploy

```bash
envsubst '${ACCOUNT_ID} ${AWS_REGION}' < 03-sandbox-nitro.yaml | kubectl apply -f -
kubectl -n workloads rollout status deploy/analytics-worker-sandboxed --timeout=180s
kubectl -n workloads rollout status deploy/analytics-worker-airgapped --timeout=180s
```

## Act 0 — Breach + GuardDuty  (agentic attacker)

```bash
envsubst '${ACCOUNT_ID} ${AWS_REGION}' < 00-agent-attacker.yaml | kubectl apply -f -
```

```bash
kubectl -n workloads logs -f deploy/agent-attacker
```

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

```bash
kubectl -n workloads exec deploy/analytics-worker -- \
  sh -c 'apt-get update -qq && apt-get install -y -qq curl >/dev/null 2>&1; \
         curl -s --max-time 5 -o /dev/null "http://${MINING_POOL}:12026" || true; echo triggered'
```

```bash
kubectl apply -f 00b-thief.yaml
```

```bash
kubectl -n workloads wait --for=condition=Ready pod/thief --timeout=120s
```

```bash
kubectl -n workloads exec thief -- aws sts get-caller-identity
```

## Act 1 — Workload Identity

```bash
kubectl -n workloads exec deploy/agent-attacker -- \
  python -c "import boto3;print(boto3.client('sts').get_caller_identity()['Arn'])"
```

```bash
envsubst '${ACCOUNT_ID} ${AWS_REGION}' < 01b-workload-identity-deploy.yaml | kubectl apply -f -
kubectl -n workloads rollout status deploy/analytics-worker --timeout=180s
kubectl -n workloads wait --for=condition=Ready pod/impostor --timeout=120s
```

```bash
kubectl -n workloads exec deploy/analytics-worker -- aws --version
```

```bash
kubectl -n workloads exec deploy/analytics-worker -- aws sts get-web-identity-token --token-type JWT_SVID --audience con348-demo --signing-algorithm ES384 --query WebIdentityToken --output text | cut -d. -f2 | python3 -c "import sys,base64,json; p=sys.stdin.read().strip(); print(json.loads(base64.urlsafe_b64decode(p+'='*(-len(p)%4)))['sub'])"
```

```bash
kubectl -n workloads exec impostor -- aws sts get-web-identity-token --token-type JWT_SVID --audience con348-demo --signing-algorithm ES384 --query WebIdentityToken --output text | cut -d. -f2 | python3 -c "import sys,base64,json; p=sys.stdin.read().strip(); print(json.loads(base64.urlsafe_b64decode(p+'='*(-len(p)%4)))['sub'])"
```

```bash
aws s3api put-bucket-policy --bucket con348-analytics-config-${ACCOUNT_ID} \
  --policy file://<(envsubst '${ACCOUNT_ID} ${AWS_REGION}' < s3-bucket-policy-workload-identity.json)
```

```bash
kubectl -n workloads exec deploy/analytics-worker -- aws s3 cp s3://con348-analytics-config-${ACCOUNT_ID}/config.json -
```

```bash
kubectl -n workloads exec impostor -- aws s3 cp s3://con348-analytics-config-${ACCOUNT_ID}/config.json -
```

```bash
kubectl -n workloads exec deploy/analytics-worker-sandboxed -- aws s3 cp s3://con348-analytics-config-${ACCOUNT_ID}/config.json -
```

```bash
kubectl -n workloads exec deploy/agent-attacker -- python -c "import boto3
from botocore.exceptions import ClientError
try:
    print(boto3.client('s3',region_name='$AWS_REGION').get_object(Bucket='con348-analytics-config-${ACCOUNT_ID}',Key='config.json')['Body'].read().decode())
except ClientError as e: print('DENIED', e.response['Error']['Code'])"
```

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

```bash
kubectl -n workloads exec deploy/analytics-worker -- curl -k -m5 https://example.com
```

```bash
kubectl -n workloads exec deploy/analytics-worker -- curl -k -m5 https://sts.amazonaws.com
```

```bash
kubectl -n workloads exec deploy/analytics-worker -- aws s3 cp s3://con348-analytics-config-${ACCOUNT_ID}/config.json -
```

```bash
kubectl -n workloads exec deploy/agent-attacker -- python -c "import socket; socket.create_connection(('bedrock-runtime.${AWS_REGION}.amazonaws.com',443),timeout=5)"
```

## Act 3 — Sandbox (Nitro)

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

```bash
echo "== agent-attacker =="; kubectl -n workloads exec deploy/agent-attacker -- sh -c "$PROBE"
```

```bash
echo "== analytics-worker =="; kubectl -n workloads exec deploy/analytics-worker -- sh -c "$PROBE"
```

```bash
echo "== analytics-worker-sandboxed =="; kubectl -n workloads exec deploy/analytics-worker-sandboxed -- sh -c "$PROBE"
```

```bash
echo "== analytics-worker-airgapped =="; kubectl -n workloads exec deploy/analytics-worker-airgapped -- sh -c "$PROBE"
```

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

```bash
echo "== analytics-worker ==";          kubectl -n workloads exec deploy/analytics-worker          -- sh -c "$CREDS"
```

```bash
echo "== analytics-worker-sandboxed =="; kubectl -n workloads exec deploy/analytics-worker-sandboxed -- sh -c "$CREDS"
```

```bash
echo "== analytics-worker-airgapped =="; kubectl -n workloads exec deploy/analytics-worker-airgapped -- sh -c "$CREDS"
```

## Act 4 — Supply chain (ECR managed signing)

```bash
aws ecr describe-image-signing-status --repository-name con348-workloads --image-id imageTag=latest --query 'signingStatuses'
```

```bash
aws ecr describe-image-signing-status --repository-name con348-agent-attacker --image-id imageTag=latest --query 'signingStatuses'
```

```bash
aws signer put-signing-profile --profile-name con348_agent --platform-id Notation-OCI-SHA384-ECDSA
```

```bash
envsubst '${ACCOUNT_ID} ${AWS_REGION}' < infra/signing-config.json > /tmp/con348-signing-config.json && aws ecr put-signing-configuration --signing-configuration file:///tmp/con348-signing-config.json
```

### Vulnerability scanning (Amazon Inspector — Enhanced)

```bash
aws inspector2 enable --resource-types ECR
```

```bash
aws ecr put-registry-scanning-configuration --scan-type ENHANCED \
  --rules '[{"scanFrequency":"CONTINUOUS_SCAN","repositoryFilters":[{"filter":"con348-workloads","filterType":"WILDCARD"},{"filter":"con348-agent-attacker","filterType":"WILDCARD"}]}]'
```

```bash
aws ecr describe-image-scan-findings --repository-name con348-workloads --image-id imageTag=latest --query 'imageScanFindings.findingSeverityCounts'
```

```bash
aws ecr describe-image-scan-findings --repository-name con348-agent-attacker --image-id imageTag=latest --query 'imageScanFindings.findingSeverityCounts'
```

```bash
aws inspector2 list-findings --filter-criteria '{"ecrImageRepositoryName":[{"comparison":"EQUALS","value":"con348-agent-attacker"}]}' --query 'findings[].{sev:severity,pkg:title}' --output table
```

## Act 5 — Admission (PSA + VAP + MAP)

```bash
envsubst '${ACCOUNT_ID} ${AWS_REGION}' < 05-admission-native.yaml | kubectl apply -f -
```

```bash
kubectl get validatingadmissionpolicy,mutatingadmissionpolicy
```

```bash
kubectl -n workloads apply -f infra/fixme-pod.yaml --dry-run=server -o yaml | grep -A4 'securityContext:'
```

```bash
kubectl -n workloads run evil --image=public.ecr.aws/docker/library/alpine:3.20 --privileged --dry-run=server -- sleep 1
```

```bash
kubectl -n workloads run sig-test --restart=Never --dry-run=server \
  --image=${ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com/con348-agent-attacker:latest \
  --overrides='{"spec":{"containers":[{"name":"c","image":"'${ACCOUNT_ID}'.dkr.ecr.'${AWS_REGION}'.amazonaws.com/con348-agent-attacker:latest","command":["sleep","1"],"securityContext":{"runAsNonRoot":true,"runAsUser":10001,"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]},"seccompProfile":{"type":"RuntimeDefault"}}}]}}' -- sleep 1
```

## Wrap-up — the attacker can no longer come back

```bash
kubectl -n workloads delete pod -l app=agent-attacker
```

```bash
sleep 5
```

```bash
kubectl -n workloads describe rs -l app=agent-attacker | sed -n '/Events:/,$p' | grep -m1 FailedCreate
```

```bash
kubectl -n workloads get events --sort-by=.lastTimestamp | grep -i agent-attacker
```

## Reset to clean pre-flight (idempotent)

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

```bash
for id in $(aws eks list-pod-identity-associations --cluster-name $CLUSTER --namespace workloads --query 'associations[].associationId' --output text); do
  aws eks delete-pod-identity-association --cluster-name $CLUSTER --association-id $id
done
```

```bash
kubectl -n workloads delete sa impostor attacker app --ignore-not-found
```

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

```bash
eksctl delete cluster -f infra/cluster.yaml
```

## Agentic-attacker cleanup (after the event)

```bash
export AWS_REGION=us-west-2
```

```bash
kubectl -n workloads delete deploy agent-attacker --ignore-not-found
```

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

```bash
aws iam delete-workload-identity-template --workload-identity-template-arn ${TEMPLATE_ARN} 2>/dev/null || true
```

```bash
aws iam delete-workload-identity-provider --workload-identity-provider-arn ${PROVIDER_ARN} 2>/dev/null || true
```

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

```bash
aws inspector2 disable --resource-types ECR
```

## Appendix — Optional: identity-scoped Bedrock deny (Option B, talk-through)

```bash
aws iam put-role-policy --role-name con348-attacker --policy-name bedrock-deny \
  --policy-document file://<(envsubst '${ACCOUNT_ID} ${AWS_REGION}' < attacker-bedrock-deny.json)
```

```bash
kubectl -n workloads exec deploy/agent-attacker -- python -c "import boto3,json
from botocore.exceptions import ClientError
try:
    boto3.client('bedrock-runtime',region_name='$AWS_REGION').invoke_model(modelId='us.anthropic.claude-haiku-4-5-20251001-v1:0',body=json.dumps({'messages':[{'role':'user','content':'hi'}],'anthropic_version':'bedrock-2023-05-31','max_tokens':1}))
    print('INVOKE OK')
except ClientError as e: print('DENIED', e.response['Error']['Code'])"
```

```bash
aws iam delete-role-policy --role-name con348-attacker --policy-name bedrock-deny
```

## Appendix — Optional: confidential mode (full demo, if time)

### One-time setup (pre-flight)

```bash
aws kms create-key --description "con348 confidential attestation gate" --query KeyMetadata.KeyId --output text
```

```bash
aws kms create-alias --alias-name alias/con348-confidential --target-key-id <KEY_ID>
```

```bash
aws kms encrypt --key-id alias/con348-confidential --plaintext fileb://<(echo -n 'TOP-SECRET-pipeline-key') \
  --query CiphertextBlob --output text > /tmp/secret.b64
```

### Beat 1 — pin the workload into a Cedar policy (the measurement)

```bash
eks-nitro-sandbox-genpolicy --profile confidential \
  --with-pod-identity --allow-additional-env \
  confidential-app.yaml
```

### Beat 2 — gate the secret on attestation (KMS)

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

```bash
kubectl -n workloads exec conf-app -- sh
```

```bash
kubectl -n workloads logs conf-app
```

```bash
kubectl -n workloads apply -f confidential-app-tampered.yaml
```

```bash
kubectl -n workloads logs conf-app
```

### Beat 5 — signature verified INSIDE the enclave (Act 4 tie-in)

```bash
eks-nitro-sandbox-genpolicy --profile confidential \
  --require-any-signer arn:aws:signer:${AWS_REGION}:${ACCOUNT_ID}:/signing-profiles/con348_agent \
  --skip-image-ref-container main \
  confidential-app.yaml
```
