FROM python:3.11-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY pyproject.toml uv.lock* ./
RUN pip install --no-cache-dir -U pip && \
    pip install --no-cache-dir \
      "aio-pika>=9.5.0" \
      "fastapi>=0.168.0" \
      "httpx>=0.28.0" \
      "langchain>=1.7.0" \
      "langchain-milvus>=0.4.0" \
      "langchain-ollama>=1.2.0" \
      "langchain-openai>=1.8.9" \
      "langchain-text-splitters>=1.2.0" \
      "langfuse>=5.3.0" \
      "langgraph>=1.3.3" \
      "langgraph-checkpoint-mysql[aiomysql]>=3.0.0" \
      "mineru-open-sdk>=0.2.5" \
      "openai>=3.68.0" \
      "pydantic-settings>=2.16.4" \
      "pymupdf>=1.26.0" \
      "cryptography" \
      "pymysql==1.1.1" \
      "python-multipart>=0.0.34" \
      "redis>=8.2.1" \
      "sqlalchemy>=2.0" \
      "uvicorn[standard]>=0.56.0"

COPY . .

EXPOSE 8000

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]
