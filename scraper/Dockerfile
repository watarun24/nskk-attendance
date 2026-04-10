# Playwright official image bundles Chromium, so we don't need a separate install step.
FROM mcr.microsoft.com/playwright/python:v1.44.0-jammy

WORKDIR /app

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application source
COPY main.py .

# Cloud Run standard port
ENV PORT=8080

EXPOSE 8080

# Use gunicorn for production; single worker because Playwright uses asyncio.run()
# per request (stateless), so multiple workers are fine but keep it simple here.
CMD exec gunicorn \
      --bind "0.0.0.0:${PORT}" \
      --workers 1 \
      --threads 4 \
      --timeout 300 \
      main:app
