# CON320 — Building and securing AI agents on Amazon EKS

**AWS re:Invent 2026** · Workshop · 300 - Advanced

In this workshop, you built, secured and sandboxed AI agents on Amazon EKS. Every model call went to Amazon Bedrock through the Agent Router, a proxy in the cluster that carries the AWS identity so the agents never handle credentials. You built an agent with the Strands Agents SDK, traced it with Langfuse, gave it tools over MCP behind agentgateway, and limited each persona to specific tools. You then ran model-generated code and an autonomous coding agent in AWS Nitro Sandboxes, where each pod runs in its own hardware-isolated microVM.

The links below follow the workshop's modules, so you can go deeper on the part you care about most.

## Building agents on Amazon EKS

- [Strands Agents SDK](https://github.com/strands-agents/sdk-python) - the framework used to build the agents
- [Agent Router](https://github.com/theagentrouter/agent-router) - the proxy that sends model calls to Amazon Bedrock with the cluster's AWS identity
- [Amazon Bedrock documentation](https://docs.aws.amazon.com/bedrock/) - the models behind every agent call
- [Langfuse documentation](https://langfuse.com/docs) - tracing and observability for the agents
- [Model Context Protocol](https://modelcontextprotocol.io/) - the protocol the agent tools use
- [agentgateway](https://agentgateway.dev/) - the gateway that fronts the MCP server and enforces per-tool, per-persona authorization
- [Kubernetes Gateway API](https://gateway-api.sigs.k8s.io/) - the routing API agentgateway implements
- [Amazon Bedrock AgentCore Gateway](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway.html) - the managed option for exposing tools to agents
- [Amazon Cognito documentation](https://docs.aws.amazon.com/cognito/) - the identity provider behind the persona-based access
- [EKS Pod Identity](https://docs.aws.amazon.com/eks/latest/userguide/pod-identities.html) - how pods get AWS permissions without stored credentials
- [Automate cluster infrastructure with EKS Auto Mode](https://docs.aws.amazon.com/eks/latest/userguide/automode.html) - the compute the workshop cluster runs on

## Agent sandboxing

- [Sandboxing on Amazon EKS](https://docs.aws.amazon.com/eks/latest/userguide/sandboxing.html) - AWS Nitro Sandboxes and the `isolated-sandbox` runtime class
- [Agent Sandbox](https://agent-sandbox.sigs.k8s.io/) - the Kubernetes SIG project for managing isolated, single-use agent workloads

## Get hands-on
- [AWS Workshops (awsworkshop.io)](https://awsworkshop.io/?trk=82bc7088-8d85-4938-9dad-51db99c48135&sc_channel=el) — hands-on workshops from AWS and AWS Partners

## Amazon EKS resources
- [Amazon EKS product page](https://aws.amazon.com/eks/)
- [Amazon EKS User Guide](https://docs.aws.amazon.com/eks/latest/userguide/what-is-eks.html)
- [Amazon EKS Best Practices Guide](https://docs.aws.amazon.com/eks/latest/best-practices/introduction.html)
- [EKS Workshop](https://www.eksworkshop.com/)

## Related services and tools
- [EKS Blueprints for Terraform](https://aws-ia.github.io/terraform-aws-eks-blueprints/)

## More from AWS Containers
- [AWS Containers blog](https://aws.amazon.com/blogs/containers/)
- [AWS Containers public roadmap](https://github.com/aws/containers-roadmap)

## Session materials
- Slides: _added after the event_
- Code samples: _added by the speakers_
