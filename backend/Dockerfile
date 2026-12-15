FROM python:3.11-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY pyproject.toml uv.lock* ./
RUN pip install --no-cache-dir -U pip && \
    pip install --no-cache-dir \
      "fastapi>=0.115.0" "uvicorn[standard]>=0.32.0" "pydantic-settings>=2.6.0" \
      "sqlalchemy>=2.0" "pymysql==1.1.1" "python-multipart>=0.0.12" \
      "openai>=1.55.0" "langchain-openai>=0.2.0" "langchain-milvus>=0.1.0" \
      "langchain-ollama>=0.2.0" "langchain-text-splitters>=0.3.0" \
      "langgraph>=0.2.0" "langgraph-checkpoint-mysql[aiomysql]>=2.0.0" \
      "langfuse>=2.0.0" "redis>=5.0.0"

COPY . .

EXPOSE 8000

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]
