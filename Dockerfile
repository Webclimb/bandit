FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY bandit_orchestrator ./bandit_orchestrator
COPY config ./config
COPY fixtures ./fixtures
RUN useradd --uid 10001 app
USER app
CMD ["python", "-m", "bandit_orchestrator.main"]
