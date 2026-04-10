FROM python:3.12-slim

WORKDIR /app

# Install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application source
COPY app.py .
COPY templates/ templates/

# Cloud Run standard port
ENV PORT=8080

EXPOSE 8080

# gunicorn: 2 workers x 4 threads, 30s timeout is fine for a read-heavy UI
CMD exec gunicorn \
      --bind "0.0.0.0:${PORT}" \
      --workers 2 \
      --threads 4 \
      --timeout 30 \
      app:app
