FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# Allow the deployed frontend's origin, e.g.
#   docker run -e ARGUS_CORS_ORIGINS=https://your-app.vercel.app ...
ENV ARGUS_CORS_ORIGINS=http://localhost:5173
EXPOSE 8000

# Sessions live in memory, so run a single worker (see README, "Limitations").
CMD ["sh", "-c", "uvicorn app.api.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
