FROM python:3.11-slim@sha256:07d4824036af339fa1b6ef769cc99d9c10a141769538b52b3b597c84f7a7b535
WORKDIR /app
COPY requirements-linux.lock.txt .
RUN pip install --no-cache-dir -r requirements-linux.lock.txt && pip check
COPY src ./src
COPY data/policies/sample_policies.json ./data/policies/sample_policies.json
COPY data/policies/raw ./data/policies/raw
COPY data/entities ./data/entities
COPY data/eval/midlevel-v1/dev.jsonl ./data/eval/midlevel-v1/dev.jsonl
COPY data/eval/advanced-v1 ./data/eval/advanced-v1
COPY data/eval/career-v1 ./data/eval/career-v1
COPY data/eval/career-release-v1 ./data/eval/career-release-v1
COPY scripts ./scripts
COPY Dockerfile compose.clean.yml compose.career.yml compose.career-acceptance.yml ./
COPY compose.plan2.yml compose.postgres.yml ./
COPY compose.knowledge.yml ./
COPY data/eval/midlevel-v1/manifest.json ./data/eval/midlevel-v1/manifest.json
COPY app.py README.md ./
ENV PYTHONPATH=/app/src
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/ready', timeout=4)"
CMD ["uvicorn", "compliance_agent.api:app", "--host", "0.0.0.0", "--port", "8000"]
