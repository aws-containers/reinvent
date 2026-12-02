# CON348 v2 — Act 4: Supply chain / Data / Attestation (~5 min, talk track + 1 live check)

## Live check (pick one)
```bash
# Signed image verification (AWS Signer + Notation)
notation verify <ACCOUNT>.dkr.ecr.<REGION>.amazonaws.com/analytics-worker@sha256:<DIGEST>
# or show the ECR image's signature/scan status
aws ecr describe-image-scan-findings --repository-name analytics-worker --image-id imageDigest=sha256:<DIGEST>
```

## Talk track
- **Supply chain:** AWS Signer, Inspector scanning, pinned digests, build provenance (SLSA).
- **Data:** Secrets Manager + Secrets Store CSI Driver (mount, not in code); etcd envelope encryption with a customer-managed KMS key; encryption at rest and in transit.
- **Attestation — keep these two separate:**
  - Image attestation: how and where the image was built.
  - Sandbox attestation: the confidential Nitro sandbox runtime proving what runs inside the micro-VM.
- ⚠️ Don't tie either to Workload Identity's attestation facts unless the service team confirms.
