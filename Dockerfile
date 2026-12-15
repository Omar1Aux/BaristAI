FROM ghcr.io/astral-sh/uv:0.13.15 AS uv
FROM python:3.12-slim AS python-base
FROM python-base AS build
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --no-cache --no-managed-python

FROM python-base
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH="/app/.venv/bin:$PATH"
COPY --from=build /app/.venv /app/.venv
COPY baristai/ ./baristai/
COPY demo_shots.csv ./
USER 10001:10001
EXPOSE 5000
HEALTHCHECK --interval=10s --timeout=3s --retries=3 CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5000/healthz',timeout=2).read()"]
CMD ["waitress-serve", "--listen=0.0.0.0:5000", "--threads=12", "--max-request-body-size=8192", "--call", "baristai.web:create_app"]
