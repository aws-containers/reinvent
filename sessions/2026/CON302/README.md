# CON302 — Hybrid Kubernetes made simple: EKS Hybrid Nodes gateway for on-prem and edge AI

**AWS re:Invent 2026** · Builders' · 300 - Advanced

In this builders' session, you worked with one Amazon EKS cluster that spans AWS and a simulated data center. EKS Auto Mode ran the cloud nodes, and a hybrid node ran in the data center, connected over AWS Site-to-Site VPN. The nodes could reach each other, but a cloud pod could not reach a pod on the hybrid node. You installed the EKS Hybrid Nodes gateway to make the hybrid pod network reachable from the VPC. You then sent regulated inference to a model running on-premises, behind a Kubernetes Service, and deleted the active gateway's node to measure the failover.

The links below follow the session's labs, so you can go deeper on the part you care about most.

## Establish pod routing with the gateway

- [Amazon EKS Hybrid Nodes overview](https://docs.aws.amazon.com/eks/latest/userguide/hybrid-nodes-overview.html) - run on-premises and edge machines as nodes in an EKS cluster
- [Amazon EKS Hybrid Nodes gateway](https://docs.aws.amazon.com/eks/latest/userguide/hybrid-nodes-gateway-overview.html) - how the gateway makes hybrid pod CIDRs reachable from the VPC
- [Get started with EKS Hybrid Nodes gateway](https://docs.aws.amazon.com/eks/latest/userguide/hybrid-nodes-gateway-getting-started.html) - install the gateway with Helm
- [Gateway configuration reference](https://docs.aws.amazon.com/eks/latest/userguide/hybrid-nodes-gateway-configuration.html) - the Helm chart values, including leader election
- [Create a Node Class for Amazon EKS](https://docs.aws.amazon.com/eks/latest/userguide/create-node-class.html#auto-node-class-spec) - the NodeClass settings the gateway nodes use, such as the source/destination check
- [Cilium VTEP integration](https://docs.cilium.io/en/stable/network/vtep/) - the VXLAN tunnel between hybrid pods and the gateway
- [aws/eks-hybrid-nodes-gateway](https://github.com/aws/eks-hybrid-nodes-gateway) - the gateway's source code

## Route inference across the boundary

- [Automate cluster infrastructure with EKS Auto Mode](https://docs.aws.amazon.com/eks/latest/userguide/automode.html) - the cloud side of the cluster
- [VPC networking and load balancing in EKS Auto Mode](https://docs.aws.amazon.com/eks/latest/userguide/auto-networking.html) - including CoreDNS in clusters that mix Auto Mode and hybrid nodes

## Measure a gateway failover

- [Gateway operations](https://docs.aws.amazon.com/eks/latest/userguide/hybrid-nodes-gateway-operations.html) - how the standby takes over the Lease and the VPC route
- [Create a Node Pool for EKS Auto Mode](https://docs.aws.amazon.com/eks/latest/userguide/create-node-pool.html) - how Auto Mode replaces the gateway's node
- [Gateway troubleshooting](https://docs.aws.amazon.com/eks/latest/userguide/hybrid-nodes-gateway-troubleshooting.html)

## Going further

- [Configure Kubernetes Network Policies for hybrid nodes](https://docs.aws.amazon.com/eks/latest/userguide/hybrid-nodes-network-policies.html) - stop the regulated tier from sending data to the cloud
- [Connect hybrid nodes](https://docs.aws.amazon.com/eks/latest/userguide/hybrid-nodes-join.html) and [Prepare credentials for hybrid nodes](https://docs.aws.amazon.com/eks/latest/userguide/hybrid-nodes-creds.html) - join an on-premises node yourself
- [Prepare networking for hybrid nodes](https://docs.aws.amazon.com/eks/latest/userguide/hybrid-nodes-networking.html) - plan the remote node and pod CIDRs
- [Enable hybrid nodes on an existing cluster or modify configuration](https://docs.aws.amazon.com/eks/latest/userguide/hybrid-nodes-cluster-update.html) - change the remote network settings later
- [Configure CNI for the Hybrid Nodes gateway](https://docs.aws.amazon.com/eks/latest/userguide/hybrid-nodes-gateway-cni.html) - use the gateway on clusters that run the Amazon VPC CNI

## Get hands-on
- [CON302 workshop](https://catalog.us-east-1.prod.workshops.aws/workshops/90db2e96-efe0-4de3-9a97-a58596eb6195/en-US) - a self-paced version of this session that runs in your own AWS account and creates billable resources
- [AWS Workshops (awsworkshop.io)](https://awsworkshop.io/?trk=39e85238-1e3e-423c-8e3e-d9342679a5c1&sc_channel=el) — hands-on workshops from AWS and AWS Partners

## Amazon EKS resources
- [Amazon EKS product page](https://aws.amazon.com/eks/)
- [Amazon EKS User Guide](https://docs.aws.amazon.com/eks/latest/userguide/what-is-eks.html)
- [Amazon EKS Best Practices Guide](https://docs.aws.amazon.com/eks/latest/best-practices/introduction.html)
- [EKS Workshop](https://www.eksworkshop.com/)

## Related services and tools
- [Karpenter](https://karpenter.sh/)

## More from AWS Containers
- [AWS Containers blog](https://aws.amazon.com/blogs/containers/)
- [AWS Containers public roadmap](https://github.com/aws/containers-roadmap)

## Session materials
- Slides: _added after the event_
- Code samples: _added by the speakers_
