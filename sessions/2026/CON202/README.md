# CON202 - Launch a production container app in under 5 minutes

**AWS re:Invent 2026** | Builders' session | 200 - Intermediate

In this builders' session, you took a storefront from a prototype to three services on Amazon ECS Express Mode. A single command deployed the UI with HTTPS, an Application Load Balancer, and auto scaling. An AWS WAF web ACL then blocked bots on the storefront, and a canary deployment shipped a new theme with zero errors. The Catalog and Cart backends joined behind a shared internal load balancer. When a broken image reached the UI, a rollback restored the previous version before it reached your users, and CloudWatch Container Insights showed what happened. To finish, you retired the UI with one command.

The links below follow the lab's chapters, so you can go deeper on the part you care about most.

## Deploy a production-ready service with Amazon ECS Express Mode

- [Amazon ECS Express Mode](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/express-service-overview.html) - the three required inputs and the defaults Express Mode applies
- [Create your first Express Mode service using the AWS CLI](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/express-service-getting-started.html) - the command you ran in the lab
- [Resources created by Express Mode services](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/express-service-work.html) - the load balancer, certificate, auto scaling, and alarms you reviewed
- [Updating Resources Outside of Express Mode](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/express-service-advanced-customization.html) - add a custom domain and customize what Express Mode created
- [Build production-ready applications without infrastructure complexity using Amazon ECS Express Mode](https://aws.amazon.com/blogs/aws/build-production-ready-applications-without-infrastructure-complexity-using-amazon-ecs-express-mode/) on the AWS News Blog

## Ship a new version with a canary deployment

- [Canary deployments](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/canary-deployment.html) - how traffic moves to the new revision after the bake time
- [Updating an Amazon ECS Express Mode service](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/express-service-update-full.html) - change the image, resources, or configuration of a running service
- [AWS WAF web ACLs](https://docs.aws.amazon.com/waf/latest/developerguide/web-acl.html) - the protection you added to the storefront load balancer
- [Automated deployments with GitHub Actions for Amazon ECS Express Mode](https://aws.amazon.com/blogs/containers/automated-deployments-with-github-actions-for-amazon-ecs-express-mode/)
- [GitHub Action for Express Mode](https://github.com/aws-actions/amazon-ecs-deploy-express-service) - deploy Express Mode services from your CI/CD pipeline

## Run multiple services on a shared Application Load Balancer

- [Express Mode network configuration](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/express-service-work.html#express-service-network-defaults) - how services in the same VPC and subnets share a load balancer
- [Amazon ECS task IAM role](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/task-iam-roles.html) and [task execution IAM role](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/task_execution_IAM_role.html) - the roles each backend runs with
- [Express Mode in AWS CloudFormation](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-ecs-expressgatewayservice.html) - define Express Mode services as infrastructure as code

## Recover from a bad deployment

- [Amazon ECS deployment circuit breaker](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/deployment-circuit-breaker.html) - how failing tasks stop a deployment
- [Best practices for Amazon ECS Express Mode services](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/express-service-best-practices.html) - rollback alarms and safe deployments
- [Amazon ECS CloudWatch Container Insights](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/cloudwatch-container-insights.html) - the cluster, service, and task metrics you inspected

## Retire a service

- [Delete Express Mode services](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/express-service-delete-task.html) - what Express Mode removes when you delete a service

## Get hands-on

- [Express Mode learning path in the Amazon ECS Immersion Day](https://catalog.workshops.aws/ecs-immersion-day/en-US/30-lp-express) - a self-paced version of this lab that runs in your own AWS account
- [AWS Workshops (awsworkshop.io)](https://awsworkshop.io/?trk=4840ea1e-aff5-4d4e-ac25-23d2c58b6341&sc_channel=el) - hands-on workshops from AWS and AWS Partners

## Amazon ECS resources

- [Amazon ECS product page](https://aws.amazon.com/ecs/)
- [Amazon ECS Express Mode documentation](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/express-service-overview.html)
- [Amazon ECS best practices](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/ecs-best-practices.html)

## More from AWS Containers

- [AWS Containers blog](https://aws.amazon.com/blogs/containers/)
- [AWS Containers public roadmap](https://github.com/aws/containers-roadmap)
