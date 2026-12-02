# CON348 v3 agentic attacker image. "Unsigned, generic" on purpose (Act 4 story).
FROM public.ecr.aws/docker/library/python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY agent.py .
# Default entrypoint runs the agent once (use as a Job). The k8s Deployment
# overrides this to run-then-sleep so the pod persists for Acts 1 and 3.
ENTRYPOINT ["python", "-u", "agent.py"]
