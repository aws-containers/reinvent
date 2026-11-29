#!/bin/bash
set -e

# Run from this script's folder so the relative paths below work from anywhere
cd "$(dirname "$0")"

# ai-on-eks is cloned (not a submodule) into sessions/2026/CON411/ai-on-eks,
# pinned to a known-good commit. Override with AI_ON_EKS_COMMIT=<sha> ./install.sh
AI_ON_EKS_REPO="https://github.com/awslabs/ai-on-eks.git"
AI_ON_EKS_COMMIT="${AI_ON_EKS_COMMIT:-0a029691fb58f88c265cacf382193521c0cc0c46}"
AI_ON_EKS_DIR="../ai-on-eks"

fetch_ai_on_eks() {
  if [ ! -d "$AI_ON_EKS_DIR/.git" ]; then
    git init -q "$AI_ON_EKS_DIR"
    git -C "$AI_ON_EKS_DIR" remote add origin "$AI_ON_EKS_REPO"
  fi
  if [ "$(git -C "$AI_ON_EKS_DIR" rev-parse HEAD 2>/dev/null)" != "$AI_ON_EKS_COMMIT" ]; then
    echo "Fetching ai-on-eks at $AI_ON_EKS_COMMIT"
    git -C "$AI_ON_EKS_DIR" fetch -q --depth 1 origin "$AI_ON_EKS_COMMIT"
    git -C "$AI_ON_EKS_DIR" checkout -q --detach FETCH_HEAD
  fi
}

fetch_ai_on_eks

# Copy the base into the folder
mkdir -p ./terraform/_LOCAL
cp -r "$AI_ON_EKS_DIR"/infra/base/terraform/* ./terraform/_LOCAL
cp helm-values/*.yaml ./terraform/_LOCAL/helm-values/
cp nodepools/*.yaml ./terraform/_LOCAL/karpenter-resources/karpenter/
cd terraform/_LOCAL
source ./common.sh
exit 0
bootstrap
terraform_cleanup
terraform_init
terraform_apply
