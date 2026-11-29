# re:Invent 2026 - CON411 - Scale, optimize, and deploy inference with Karpenter and EKS Auto Mode

## Capacity Requirements

The topology-aligned examples target `p5.48xlarge` (8x H100, 32 EFA). \
We recommend using [EC2 Capacity Blocks](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-capacity-blocks.html) for the P-family instances. When purchasing a Capacity Block, **tag the reservation with `ai-on-eks=true`** — Karpenter's GPU NodePool discovers and launches instances into Capacity Blocks matching this tag.

## Get the code

The session code lives in `sessions/2026/CON411` of the [aws-containers/reinvent](https://github.com/aws-containers/reinvent) repository:

```bash
git clone https://github.com/aws-containers/reinvent.git
cd reinvent/sessions/2026/CON411
```

Run every command in this guide from `sessions/2026/CON411`.

The deployment builds on [awslabs/ai-on-eks](https://github.com/awslabs/ai-on-eks). You don't need to clone it yourself: `install.sh` and `cleanup.sh` clone it into `ai-on-eks/` at a pinned commit the first time they run, and reuse that copy on later runs. The folder is listed in `.gitignore`.

### Session layout

| Path | Contents |
|---|---|
| `ai-on-eks/` | Created by `install.sh`: the upstream ai-on-eks Terraform base and add-ons at the pinned commit. Do not edit; it is not committed. |
| `blueprint/install.sh` | Clones ai-on-eks if needed, copies the base into `blueprint/terraform/_LOCAL`, adds the overrides below, then runs `terraform apply`. |
| `blueprint/cleanup.sh` | Clones ai-on-eks if needed, copies the base into `blueprint/terraform/_LOCAL`, then runs `terraform destroy`. |
| `blueprint/terraform/blueprint.tfvars` | Variables for this deployment. |
| `blueprint/helm-values/` | Helm values that replace the base files of the same name (NVIDIA GPU Operator). |
| `blueprint/nodepools/` | Extra Karpenter NodePools and EC2NodeClasses (`gpu-consumable`, `gpu-g7-2xlarge-static`). |
| `examples/` | DRA `ResourceClaimTemplate`s, vLLM, NCCL and DRA example workloads. |

`blueprint/terraform/_LOCAL` is generated on every run and is listed in `.gitignore`. Make changes in `blueprint/`, not in `_LOCAL`.

### Use a different ai-on-eks commit

The pinned commit is set by `AI_ON_EKS_COMMIT` at the top of `blueprint/install.sh` and `blueprint/cleanup.sh`. To try another commit for one run, pass the full commit SHA:

```bash
(cd blueprint && AI_ON_EKS_COMMIT=<FULL_COMMIT_SHA> ./install.sh)
```

Use the same commit for `cleanup.sh` that you deployed with. To change the default, update the SHA in both scripts.

After you change the commit, check that the overrides in `blueprint/helm-values/` still match the upstream files they replace, for example:

```bash
diff ai-on-eks/infra/base/terraform/helm-values/nvidia-gpu-operator.yaml blueprint/helm-values/nvidia-gpu-operator.yaml
```

## Deploy Infrastructure

The `install.sh` script clones ai-on-eks at the pinned commit if `ai-on-eks/` is missing, copies the shared Terraform base into a local `blueprint/terraform/_LOCAL` workspace, bootstraps the backend, and runs `terraform apply` with [`blueprint/terraform/blueprint.tfvars`](blueprint/terraform/blueprint.tfvars).

```hcl
name                             = "riv26-con411"
enable_aws_dranet                = true
enable_nvidia_device_plugin      = false
enable_nvidia_dra_driver         = true
enable_nvidia_gpu_operator       = true
enable_leader_worker_set         = true
enable_mpi_operator              = true
enable_s3_models_storage         = true
s3_models_inference_sa_namespace = "inference"
s3_models_sync_sa_namespace      = "inference"
ami_family                       = "al2023"
eks_cluster_version              = "1.37"
```

Edit `blueprint/terraform/blueprint.tfvars` to match your environment. The most common changes are the AWS region and the EKS control plane version.

You can control the deployment region in any of the following ways:
* Edit the `blueprint.tfvars` file and modify the `region` variable.
* Set the `AWS_REGION=<AWS_REGION>` environment variable.

> Default AWS region is `us-west-2`

Run the installer:

```bash
(cd blueprint && ./install.sh)
```

This step can take 20-30 minutes on a first run while the cluster and node groups come up.

## Prepare environment

### 1. Configure kubectl

Point `kubectl` at the new cluster. Setting `KUBECONFIG` to a file in the `blueprint` directory keeps the cluster context separate from your default kubeconfig; the Terraform `configure_kubectl` output then runs `aws eks update-kubeconfig` against it:

```bash
export KUBECONFIG=${PWD}/blueprint/.kubeconfig.yaml
eval $(terraform -chdir="./blueprint/terraform/_LOCAL" output -raw configure_kubectl)
```

### 2. Wait for ArgoCD applications to be healthy

The platform add-ons, including both DRA drivers, are delivered as ArgoCD applications. Wait for every application to report `Healthy` before continuing. This waits up to 10 minutes:

```bash
kubectl wait --for=jsonpath='{.status.health.status}'=Healthy \
  applications.argoproj.io --all \
  -n argocd \
  --timeout=600s
```

### 3. Set environment variables

Read the S3 bucket name and the two ServiceAccount names back out of the Terraform outputs and export them into your shell. \
The recipes and the model-cache guide reference these variables (`$S3_BUCKET`, `$MODEL_SYNC_SA`, `$INFERENCE_SA`) directly, so export them in the same shell you will run those steps from:

```bash
eval "$(
  terraform -chdir="./blueprint/terraform/_LOCAL" output -json | jq -r '
    "export S3_BUCKET=" + (.s3_models_buckets_name.value[0]),
    "export MODEL_SYNC_SA=" + (.s3_models_sync_sa.value),
    "export INFERENCE_SA=" + (.s3_models_inference_sa.value)
  '
)"
echo $S3_BUCKET
echo $MODEL_SYNC_SA
echo $INFERENCE_SA
```

- `S3_BUCKET` — the bucket where model weights are stored.
- `MODEL_SYNC_SA` — the ServiceAccount used by the sync Job to **write** weights to S3.
- `INFERENCE_SA` — the ServiceAccount used by inference Pods to **read** weights from S3.

### 4. Create Service Accounts for syncing and using models from S3

Create the two ServiceAccounts in the `inference` namespace. \
Terraform maps each of these names to an IAM role (via IRSA or EKS Pod Identity): the sync SA gets write access to the bucket and the inference SA gets read access. \
Splitting them keeps least-privilege boundaries between the sync workload and the serving workload.

```bash
kubectl create namespace inference
kubectl -n inference create sa $MODEL_SYNC_SA
kubectl -n inference create sa $INFERENCE_SA
```

### 5. Create HuggingFace secret with HuggingFace token

Model downloads pull from HuggingFace, which requires a token for gated models and for higher rate limits. Store your token in a Secret named `hf-token-secret`; the download and sync Jobs read it to authenticate. Replace `<HF TOKEN>` with your own token from [huggingface.co/settings/tokens](https://huggingface.co/settings/tokens).

```bash
export HF_TOKEN=<HF TOKEN>
kubectl -n inference create secret generic hf-token-secret \
  --from-literal=HF_TOKEN=${HF_TOKEN}
```

## Sync gpt-oss-120b model weight to Amazon S3

```bash
helm repo add ai-on-eks https://awslabs.github.io/ai-on-eks-charts/
helm repo update
```

```bash
export MODEL_NAME="openai/gpt-oss-120b"
helm -n inference install hf-s3-sync-model ai-on-eks/inference-charts -f - <<EOF
s3ModelCopy:
  namespace: inference
  model: $MODEL_NAME
  s3Bucket: $S3_BUCKET
  hfTokenSecret:
    name: "hf-token-secret"
    envFrom: true
  serviceAccountName: $MODEL_SYNC_SA
  requireLocalNvme: true
  storageSize: 100
  requireNetworkBandwidth: 25000
  parameters:
    fileWorkers: 15
EOF
```

**1. Wait for the Job to allocate a Pod**

The Job may take a few seconds to create its Pod, and `kubectl wait` fails immediately if no Pod matches yet. Wait for the Pod to exist, then wait for it to be ready:

```bash
until kubectl -n inference get pod -l app.kubernetes.io/name=s3-model-copy,app.kubernetes.io/instance=hf-s3-sync-model -o name | grep -q .; do sleep 5; done
kubectl -n inference wait --for=condition=ready pod -l app.kubernetes.io/name=s3-model-copy,app.kubernetes.io/instance=hf-s3-sync-model --timeout=600s
```

**2. Watch the logs**

Follow the copy job's logs to track download and upload progress. You should see the model files being pulled from HuggingFace and streamed to your S3 bucket. Download time depends on model size, the number of `fileWorkers`, and the node's network bandwidth.

```bash
kubectl -n inference logs -f -l app.kubernetes.io/name=s3-model-copy,app.kubernetes.io/instance=hf-s3-sync-model
```

**3. Confirm the Job completed**

The `logs -f` command exits when the container finishes. Verify the Job reached the `Complete` condition rather than `Failed` before cleaning up:

```bash
kubectl -n inference get job -l app.kubernetes.io/instance=hf-s3-sync-model
```

Optionally, confirm the weights landed in S3:

```bash
aws s3 ls "s3://$S3_BUCKET/$MODEL_NAME/" --recursive --human-readable --summarize
```

**4. Cleanup**

Once the Job has completed successfully and the weights are present in S3, uninstall the Helm release to remove the copy resources (Job, Pod, and associated objects). This releases the NVMe node so it can scale down.

```bash
helm -n inference uninstall hf-s3-sync-model
```

## Deploy Model - vLLM on p5.48xlarge (Run:ai Model Streamer from S3)

[`gpt-oss-120b.yaml`](examples/vllm/gpt-oss-120b.yaml) is a plain Kubernetes `Deployment` and `Service` running the upstream `vllm/vllm-openai` image.

- vLLM loads the weights with `--load-format runai_streamer` directly from `s3://$S3_BUCKET/openai/gpt-oss-120b`. The streamer reads the safetensors from S3 concurrently and copies them straight into GPU memory, with no local download.
- `--model-loader-extra-config '{"distributed":true,"concurrency":16}'`
- The Pod uses `$INFERENCE_SA` for read access to the bucket.

Scale the static nodepool

```bash
kubectl scale nodepool/gpu-p5-48xlarge-static --replicas=1
```

Wait for node to become Ready

```bash
kubectl wait node -l karpenter.sh/nodepool=gpu-p5-48xlarge-static \
  --for=condition=Ready --timeout=30m
```

```bash
kubectl -n inference apply -f examples/dra/aws-h100-gpu-efa.yaml
```

```bash
export IMAGE="vllm/vllm-openai:v0.34.0"
envsubst '${IMAGE} ${S3_BUCKET} ${INFERENCE_SA}' < examples/vllm/gpt-oss-120b.yaml | kubectl apply -n inference -f -

kubectl -n inference logs -l app.kubernetes.io/name=gpt-oss-120b-vllm --timestamps --prefix -f
```

```
Normal  Pulled     6s    kubelet            Successfully pulled image "vllm/vllm-openai:v0.34.0" in 39.491s (39.491s including waiting). Image size: 10036574238 bytes.
```

166s
```
[pod/gpt-oss-120b-vllm-5f48cfd77-kg7gr/vllm] 2026-11-19T14:03:53.528998638Z W1119 14:03:53.528000 438 torch/_opaque_base.py:6] torch._opaque_base is deprecated, use torch._custom_class_base instead
[pod/gpt-oss-120b-vllm-5f48cfd77-kg7gr/vllm] 2026-11-19T14:03:53.529328924Z W1119 14:03:53.528000 438 torch/_library/opaque_object.py:288] register_opaque_type is deprecated, use register_custom_class instead
[pod/gpt-oss-120b-vllm-5f48cfd77-kg7gr/vllm] 2026-11-19T14:03:53.529366394Z W1119 14:03:53.529000 438 torch/_library/opaque_object.py:211] typ='value' is deprecated, use typ='constant' instead
[pod/gpt-oss-120b-vllm-5f48cfd77-kg7gr/vllm] 2026-11-19T14:04:01.081151816Z (APIServer pid=438) INFO 11-19 14:04:01 [startup.py:38]
[pod/gpt-oss-120b-vllm-5f48cfd77-kg7gr/vllm] 2026-11-19T14:04:01.081201777Z (APIServer pid=438) INFO 11-19 14:04:01 [startup.py:38]        █     █     █▄   ▄█
[pod/gpt-oss-120b-vllm-5f48cfd77-kg7gr/vllm] 2026-11-19T14:04:01.081208867Z (APIServer pid=438) INFO 11-19 14:04:01 [startup.py:38]  ▄▄ ▄█ █     █     █ ▀▄▀ █  version 0.34.0
[pod/gpt-oss-120b-vllm-5f48cfd77-kg7gr/vllm] 2026-11-19T14:04:01.081215577Z (APIServer pid=438) INFO 11-19 14:04:01 [startup.py:38]   █▄█▀ █     █     █     █  model   s3://riv26-con411-models-us-east-1-95a9aa28eed6345966f2180edd/openai/gpt-oss-120b
[pod/gpt-oss-120b-vllm-5f48cfd77-kg7gr/vllm] 2026-11-19T14:04:01.081221078Z (APIServer pid=438) INFO 11-19 14:04:01 [startup.py:38]    ▀▀  ▀▀▀▀▀ ▀▀▀▀▀ ▀     ▀
[pod/gpt-oss-120b-vllm-5f48cfd77-kg7gr/vllm] 2026-11-19T14:04:01.081225288Z (APIServer pid=438) INFO 11-19 14:04:01 [startup.py:38]
...
Loading safetensors using Runai Model Streamer:   0% Completed | 0/687 [00:00<?, ?it/s]
Loading safetensors using Runai Model Streamer:  23% Completed | 159/687 [00:02<00:06, 78.41it/s]
Loading safetensors using Runai Model Streamer:  47% Completed | 326/687 [00:04<00:04, 80.55it/s]
Loading safetensors using Runai Model Streamer:  71% Completed | 488/687 [00:07<00:03, 56.38it/s]
Loading safetensors using Runai Model Streamer: 100% Completed | 687/687 [00:10<00:00, 69.06it/s]
Loading safetensors using Runai Model Streamer: 100% Completed | 687/687 [00:10<00:00, 68.41it/s]
...
[pod/gpt-oss-120b-vllm-777f97c58c-jgkw4/vllm] 2026-11-19T13:54:07.975185749Z (EngineCore pid=1035) INFO 11-19 13:54:07 [model_runner.py:441] Model loading took 61.43 GiB memory and 18.477153 seconds
...
[pod/gpt-oss-120b-vllm-5f48cfd77-kg7gr/vllm] 2026-11-19T14:06:39.192962871Z INFO:     Started server process [438]
[pod/gpt-oss-120b-vllm-5f48cfd77-kg7gr/vllm] 2026-11-19T14:06:39.192996121Z INFO:     Waiting for application startup.
[pod/gpt-oss-120b-vllm-5f48cfd77-kg7gr/vllm] 2026-11-19T14:06:39.688704769Z INFO:     Application startup complete.
```

```bash
kubectl -n inference scale deployment/gpt-oss-120b-vllm --replicas=10
```

```bash
kubectl get nodepools
NAME                          NODECLASS                     NODES   READY   AGE
...
gpu-p5-48xlarge               gpu-p5-48xlarge               1       True    89m
gpu-p5-48xlarge-static        gpu-p5-48xlarge-static        1       True    89m
...
```


## Test

`port-forward` keeps running in the foreground. Start it in a separate terminal:

```bash
kubectl -n inference port-forward svc/gpt-oss-120b-vllm 8000:8000
```

Then send a request from another terminal:

```bash
curl -s localhost:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "openai/gpt-oss-120b",
    "messages": [{"role": "user", "content": "Explain Karpenter in one paragraph."}],
    "max_tokens": 512
  }' | jq
```


```bash
envsubst '${IMAGE} ${S3_BUCKET} ${INFERENCE_SA}' < examples/vllm/gpt-oss-120b.yaml | kubectl delete -n inference -f -
```

## Deploy Model - vLLM disaggregated prefill/decode on p5.48xlarge

This example splits gpt-oss-120b serving into a prefill role and a decode role. A router sends each request to a prefill worker first, then hands it to a decode worker, which pulls the KV cache from the prefill worker over NIXL using the LIBFABRIC (EFA) backend.

- [`gpt-oss-120b-disagg.yaml`](examples/vllm/gpt-oss-120b-disagg.yaml) is a `DisaggregatedSet` named `gpt-oss-120b-vllm-disagg` with two roles:
  - `prefill` runs vLLM with `kv_role: kv_producer`.
  - `decode` runs vLLM with `kv_role: kv_consumer`.
  - Each role runs one replica with `--tensor-parallel-size 1` and `--max-model-len 32768`.
  - `placementPolicy: ExclusiveSlice` keeps both roles in the same availability zone (`topology.kubernetes.io/zone`).
- Each Pod gets one H100 and the 4 EFA interfaces on the same PCIe root through the `aws-h100-gpu-efa` `ResourceClaimTemplate` (DRA).
- A required `podAntiAffinity` on `kubernetes.io/hostname` keeps prefill and decode on different nodes, so the KV cache moves between nodes over EFA. You need two `p5.48xlarge` nodes.
- Like the aggregated example, vLLM loads the weights with `--load-format runai_streamer` directly from `s3://$S3_BUCKET/openai/gpt-oss-120b`, using `$INFERENCE_SA` for read access.
- [`gpt-oss-120b-router.yaml`](examples/vllm/gpt-oss-120b-router.yaml) deploys `vllm-router` plus a ServiceAccount, a Role and a RoleBinding that let it list Pods. The router finds prefill and decode Pods by their `disaggregatedset.x-k8s.io/name` and `disaggregatedset.x-k8s.io/role` labels. It serves the OpenAI API on port `8000` and Prometheus metrics on port `29000`.

### Prerequisites

- The `DisaggregatedSet` CRD and its controller (`disaggregatedset.x-k8s.io/v1`) must be installed in the cluster. `install.sh` does not install them. Check that the CRD exists:

  ```bash
  kubectl get crd disaggregatedsets.disaggregatedset.x-k8s.io
  ```

- The model weights are already in S3 (see [Sync gpt-oss-120b model weight to Amazon S3](#sync-gpt-oss-120b-model-weight-to-amazon-s3)).
- `$S3_BUCKET` and `$INFERENCE_SA` are exported (see [step 3](#3-set-environment-variables)).

### 1. Scale the static nodepool to two nodes and create the ResourceClaimTemplate

Prefill and decode must run on different nodes, so scale the static nodepool to two nodes. If you already applied `aws-h100-gpu-efa.yaml` for the aggregated example, applying it again is harmless.

```bash
kubectl scale nodepool/gpu-p5-48xlarge-static --replicas=2

kubectl wait node -l karpenter.sh/nodepool=gpu-p5-48xlarge-static \
  --for=condition=Ready --timeout=30m

kubectl -n inference apply -f examples/dra/aws-h100-gpu-efa.yaml
```

### 2. Set the images

`IMAGE` must be a vLLM image built with NIXL and the LIBFABRIC backend. `ROUTER_IMAGE` must contain the `vllm-router` binary.

```bash
export IMAGE="vllm/vllm-openai:v0.34.0"
export ROUTER_IMAGE="vllm/vllm-router:v0.1.17"
```

### 3. Deploy the prefill and decode workers

```bash
envsubst '${IMAGE} ${S3_BUCKET} ${INFERENCE_SA}' < examples/vllm/gpt-oss-120b-disagg.yaml | kubectl apply -n inference -f -
```

Watch the Pods come up. The `NODE` column should show a different node for each role:

```bash
kubectl -n inference get pods -l disaggregatedset.x-k8s.io/name=gpt-oss-120b-vllm-disagg -L role -o wide -w
```

Follow the logs of each role:

```bash
kubectl -n inference logs -l role=prefill -c main --timestamps --prefix -f
kubectl -n inference logs -l role=decode -c main --timestamps --prefix -f
```

For both workers:

```bash
kubectl -n inference logs -l disaggregatedset.x-k8s.io/name=gpt-oss-120b-vllm-disagg --timestamps --prefix -f
```

Wait until both roles are Ready:

```bash
kubectl -n inference wait pod -l disaggregatedset.x-k8s.io/name=gpt-oss-120b-vllm-disagg \
  --for=condition=Ready --timeout=30m
```

### 4. Deploy the router

The router has a required Pod affinity to the `gpt-oss-120b-vllm-disagg` Pods (`topologyKey: kubernetes.io/hostname`), so it lands on the node of either the prefill or the decode Pod. Deploy it after the workers are scheduled.

```bash
envsubst '${ROUTER_IMAGE}' < examples/vllm/gpt-oss-120b-router.yaml | kubectl apply -n inference -f -

kubectl -n inference rollout status deployment/gpt-oss-120b-vllm-router
kubectl -n inference logs -l app=gpt-oss-120b-vllm-router -f
```

### 5. Test

Send requests to the router Service, not to the workers:

`port-forward` keeps running in the foreground. Start it in a separate terminal:

```bash
kubectl -n inference port-forward svc/gpt-oss-120b-vllm-router 8000:8000
```

Then send a request from another terminal:

```bash
curl -s localhost:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "openai/gpt-oss-120b",
    "messages": [{"role": "user", "content": "Explain Karpenter in one paragraph."}],
    "max_tokens": 512
  }' | jq
```

To confirm the request went through both roles, check that the prefill logs and the decode logs each show it. The router exposes its metrics on `svc/gpt-oss-120b-vllm-router` port `29000`.

### 6. Remove the disaggregated deployment

```bash
envsubst '${ROUTER_IMAGE}' < examples/vllm/gpt-oss-120b-router.yaml | kubectl delete -n inference -f -
envsubst '${IMAGE} ${S3_BUCKET} ${INFERENCE_SA}' < examples/vllm/gpt-oss-120b-disagg.yaml | kubectl delete -n inference -f -

kubectl scale nodepool/gpu-p5-48xlarge-static --replicas=0
```

## NCCL tests on p5.48xlarge with DRA (MPIJob)

[`nccl-tests-p5.yaml`](examples/nccl/nccl-tests-p5.yaml) is a Kubeflow `MPIJob` that runs `all_reduce_perf` across two `p5.48xlarge` nodes over EFA.

- Each worker Pod claims the `aws-h100-gpu-efa` `ResourceClaimTemplate` eight times. Every claim is one H100 plus the 4 EFAs on the same PCIe root, so a worker gets the full node: 8 GPUs and 32 EFAs.
- A required `podAntiAffinity` on `kubernetes.io/hostname` puts each worker on its own node, and a required `podAffinity` on `topology.kubernetes.io/zone` keeps all workers in the same AZ.
- No static nodepool is used: Karpenter launches the `p5.48xlarge` nodes just-in-time for the pending workers.
- `launcherCreationPolicy: WaitForWorkersReady` plus a TCP readiness probe on sshd (port 22) means the launcher, and `mpirun`, only start once every worker accepts SSH connections.

To run on more nodes, scale `Worker.replicas` and set `-np` to `replicas * 8`.

### 1. Create the ResourceClaimTemplate

The template must be in the same namespace as the MPIJob. If you already applied it for the vLLM examples, applying it again is harmless.

```bash
kubectl -n inference apply -f examples/dra/aws-h100-gpu-efa.yaml
```

Create the ConfigMap with the topology script. Each worker mounts it at `/opt/topology` and runs it with `--smi-topo` and then `--detailed` before starting sshd. `apply` makes the command safe to re-run after you change the script:

```bash
kubectl -n inference create configmap efa-gpu-topology \
  --from-file=examples/dra/efa_gpu_topology.py \
  --dry-run=client -o yaml | kubectl apply -f -
```

### 2. Launch the MPIJob

```bash
kubectl -n inference apply -f examples/nccl/nccl-tests-p5.yaml
```

Watch Karpenter provision the nodes, then the workers become Ready and the launcher start:

```bash
kubectl get nodeclaims -w
kubectl get nodes -l node.kubernetes.io/instance-type=p5.48xlarge \
  -L node.kubernetes.io/instance-type,topology.kubernetes.io/zone,topology.k8s.aws/network-node-layer-1,topology.k8s.aws/network-node-layer-2,topology.k8s.aws/network-node-layer-3
kubectl -n inference get pods -l training.kubeflow.org/job-name=nccl-tests-p5 -o wide -w
kubectl -n inference get resourceclaims
```

The `topology.k8s.aws/network-node-layer-1` to `-3` labels come from EC2 instance topology. Layer 1 is the top of the network hierarchy and layer 3 is the switch the instance connects to directly. Nodes that share more layers are fewer hops apart, so they usually get lower latency in NCCL collectives.

### 3. Read the results

Check the GPU and EFA topology each worker received from DRA. Every GPU should show its 4 EFAs as `PIX`/`PXB`:

```bash
kubectl -n inference logs -l training.kubeflow.org/job-name=nccl-tests-p5,training.kubeflow.org/job-role=worker --prefix --tail=-1
```

Follow the NCCL test output from the launcher:

```bash
kubectl -n inference logs -f -l training.kubeflow.org/job-name=nccl-tests-p5,training.kubeflow.org/job-role=launcher
```

### 4. Remove the MPIJob

```bash
kubectl -n inference delete -f examples/nccl/nccl-tests-p5.yaml
kubectl -n inference delete configmap efa-gpu-topology
```

Karpenter removes the empty `p5.48xlarge` nodes after the nodepool's `consolidateAfter` period.

## Share one L40S between Pods with DRA consumable memory
[`l40s-consumable-memory-22500m.yaml`](examples/dra/l40s-consumable-memory-22500m.yaml) is a `ResourceClaimTemplate` that asks the NVIDIA DRA driver for an L40S GPU (CEL selector on `productName`) and requests `22500Mi` of its memory as a consumable capacity. An L40S has about 46 GiB, so two such claims fit on one GPU.
[`deployment-l40s-consumable-memory.yaml`](examples/deployment-l40s-consumable-memory.yaml) runs 2 replicas that each reference the template. Each Pod gets its own `ResourceClaim`, and both claims should be allocated from the same GPU.
- The Deployment selects the `gpu-consumable` NodePool. Its `EC2NodeClass` carries the `karpenter.k8s.aws/nvidia-consumable-capacity: "memory"` annotation, so Karpenter counts the memory capacity when it sizes nodes. The expected result is a single node with one L40S for both Pods.
- The NodePool is tainted with `nvidia.com/gpu` and `ai-on-eks.io/gpu=consumable`. The Deployment tolerates both. The GPU Operator tolerates every `ai-on-eks.io/gpu` value through `daemonsets.tolerations` in [`nvidia-gpu-operator.yaml`](blueprint/helm-values/nvidia-gpu-operator.yaml), so the DRA kubelet plugin runs on these nodes. Check it with `kubectl -n gpu-operator get pods -o wide | grep -i dra`.
### 1. Create the ResourceClaimTemplate and the Deployment
```bash
kubectl -n inference apply -f examples/dra/l40s-consumable-memory-22500m.yaml
kubectl -n inference apply -f examples/deployment-l40s-consumable-memory.yaml
```
### 2. Watch Karpenter create the node
The Pods stay `Pending` until Karpenter launches a node. Expect one `NodeClaim` for both replicas:
```bash
kubectl get nodeclaims -l karpenter.sh/nodepool=gpu-consumable -w
kubectl get nodes -l karpenter.sh/nodepool=gpu-consumable \
  -L node.kubernetes.io/instance-type,topology.kubernetes.io/zone
kubectl -n inference get pods -l app=l40s-consumable-memory-22500m -o wide -w
```
Both Pods should show the same `NODE`.
### 3. See what DRA allocated
Each Pod has a generated `ResourceClaim`, and both should be `allocated,reserved`:
```bash
kubectl -n inference get resourceclaims
```
Compare the allocation of the two claims. The `device` (GPU) and `pool` (node) must be identical, and `consumedCapacity` should show the requested memory:
```bash
kubectl -n inference get resourceclaims -o custom-columns='NAME:.metadata.name,POOL:.status.allocation.devices.results[0].pool,DEVICE:.status.allocation.devices.results[0].device,CONSUMED:.status.allocation.devices.results[0].consumedCapacity'
kubectl -n inference get resourceclaims -o yaml | grep -B2 -A12 "allocation:"
```
Look at the GPU the driver published, including its total memory capacity:
```bash
kubectl get resourceslices -o yaml | grep -B5 -A25 "NVIDIA L40S"
```
### 4. Exec into each Pod
Both Pods should report the same GPU UUID, which shows they share one physical GPU:
```bash
for pod in $(kubectl -n inference get pods -l app=l40s-consumable-memory-22500m -o name); do
  echo "=== $pod"
  kubectl -n inference exec $pod -- nvidia-smi -L
  kubectl -n inference exec $pod -- nvidia-smi --query-gpu=name,uuid,memory.total,memory.used --format=csv
done
```
To work interactively in a single Pod:
```bash
kubectl -n inference exec -it deploy/l40s-consumable-memory-22500m -- bash
```
### 5. Scale to see the capacity limit
Two claims use `45000Mi` of the GPU. A third replica cannot fit on the same GPU, so Karpenter should add a second node:
```bash
kubectl -n inference scale deployment/l40s-consumable-memory-22500m --replicas=3
kubectl get nodeclaims -l karpenter.sh/nodepool=gpu-consumable -w
```
### 6. Remove the example
```bash
kubectl -n inference delete -f examples/deployment-l40s-consumable-memory.yaml
kubectl -n inference delete -f examples/dra/l40s-consumable-memory-22500m.yaml
```
Karpenter removes the empty node after the NodePool's `consolidateAfter` period (30s).
## Split a g7.2xlarge GPU into media and compute MIG devices with DRA

A `g7.2xlarge` has one NVIDIA RTX PRO 4500 Blackwell GPU (32 GB). The NVIDIA DRA driver publishes it as the full GPU plus MIG profiles (see [`g7-2xlarge-resourceslices.txt`](examples/dra/g7-2xlarge-resourceslices.txt)). Two of those profiles differ only in their media engines:

| Profile | SMs | Memory | Decoders | Encoders | JPEG engines |
|---|---|---|---|---|---|
| `1g.16gb+me.all` | 42 | 16 GB | 3 | 3 | 2 |
| `1g.16gb-me` | 42 | 16 GB | 0 | 0 | 0 |

[`g7-gpu-media-compute.yaml`](examples/dra/g7-gpu-media-compute.yaml) holds two `ResourceClaimTemplate`s with one request each. Both use CEL on `productName`, `type` and the `decoders`, `encoders` and `jpegEngines` capacities, not on the profile name:

- `g7-gpu-media` matches a MIG device with at least 3 decoders, 3 encoders and 2 JPEG engines and at most 42 SMs. The SM cap excludes the `2g.32gb` devices, which also have all the media engines but use the whole GPU.
- `g7-gpu-compute` matches a MIG device with no decoders, encoders or JPEG engines.

The two devices use different memory slices (0-2 and 3-5), so both fit on the one GPU.

[`g7-media-compute-pods.yaml`](examples/g7-media-compute-pods.yaml) runs two Pods. `g7-media` references `g7-gpu-media` and `g7-compute` references `g7-gpu-compute`. Each Pod gets its own `ResourceClaim` with one MIG device. The Pods select the `gpu-g7-2xlarge-static` NodePool, which has `replicas: 0` and must be scaled up.

### 1. Scale the nodepool

```bash
kubectl scale nodepool/gpu-g7-2xlarge-static --replicas=1
kubectl wait node -l karpenter.sh/nodepool=gpu-g7-2xlarge-static \
  --for=condition=Ready --timeout=30m
```

### 2. Create the templates and the Pods

```bash
kubectl -n inference apply -f examples/dra/g7-gpu-media-compute.yaml
kubectl -n inference apply -f examples/g7-media-compute-pods.yaml
kubectl -n inference get pods g7-media g7-compute -o wide
```

Both Pods should land on the same node.

### 3. See what DRA allocated

Each Pod has a generated `ResourceClaim`, and both should be `allocated,reserved`:

```bash
kubectl -n inference get resourceclaims
```

Show the device each claim received:

```bash
kubectl -n inference get resourceclaims -o custom-columns='NAME:.metadata.name,REQUEST:.status.allocation.devices.results[0].request,POOL:.status.allocation.devices.results[0].pool,DEVICE:.status.allocation.devices.results[0].device'
```

The `media` claim should get a `meall` device and the `compute` claim a `me` device (for example `gpu-0-mig-1g16gb-meall-64-0` and `gpu-0-mig-1g16gb-me-66-3`). Both share the same `POOL`.

### 4. Exec into each Pod

Each Pod only sees the device of its own request. Compare the output of the two Pods:

```bash
for pod in g7-media g7-compute; do
  echo "=== $pod"
  kubectl -n inference exec $pod -- nvidia-smi -L
  kubectl -n inference exec $pod -- nvidia-smi
done
```

To work interactively in a Pod:

```bash
kubectl -n inference exec -it g7-media -- bash
```

### 5. Remove the example

```bash
kubectl -n inference delete -f examples/g7-media-compute-pods.yaml
kubectl -n inference delete -f examples/dra/g7-gpu-media-compute.yaml
kubectl scale nodepool/gpu-g7-2xlarge-static --replicas=0
```

## Cleanup

Delete any example Pods first so Karpenter can drain the GPU nodes, then tear down the cluster. This destroys all Terraform-managed resources created by `install.sh`:

```bash
(cd blueprint && ./cleanup.sh)
```


