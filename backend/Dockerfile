FROM python:3.14-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app

COPY requirements.txt requirements-runtime.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --system --uid 10001 insightforge
COPY app app
COPY alembic.ini retail_data.py configure_agent_reader.py ./
COPY migrations migrations

USER insightforge
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
