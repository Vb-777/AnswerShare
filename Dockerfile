FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml ./
COPY answershare ./answershare
COPY migrations ./migrations
COPY alembic.ini ./
RUN pip install --no-cache-dir .
RUN useradd -m app && mkdir -p /app/traces /app/cache && chown -R app /app
USER app
EXPOSE 8080
# migrations run on release (fly.toml release_command); the web process only serves
CMD ["uvicorn", "answershare.api:app", "--host", "0.0.0.0", "--port", "8080"]
