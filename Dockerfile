FROM python:3.12-slim
RUN apt-get update && apt-get install -y curl && \
    curl -fsSL https://deb.nodesource.com/setup_22.x | bash - && \
    apt-get install -y nodejs && \
    npm install -g @anthropic-ai/claude-code && \
    apt-get clean && rm -rf /var/lib/apt/lists/*
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
WORKDIR /app
RUN adduser --disabled-password --gecos "" --no-create-home appuser
COPY pyproject.toml .
COPY .claude/ .claude/
COPY src/ src/
COPY profiles/ profiles/
RUN pip install --no-cache-dir -e .
RUN mkdir -p /data && chown appuser /data
EXPOSE 8000
ENTRYPOINT ["/entrypoint.sh"]
CMD ["uvicorn", "curated_feeds.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-use-colors"]
