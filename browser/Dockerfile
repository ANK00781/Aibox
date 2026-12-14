# Playwright image already ships Chromium + the Python binding.
FROM mcr.microsoft.com/playwright/python:v1.44.0-jammy

WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    AIAGG_WORKER_PORT=8090 \
    AIAGG_WORKER_HOST=0.0.0.0 \
    AIAGG_HEADLESS=1

COPY app ./app

EXPOSE 8090
CMD ["python", "-m", "app.browser.worker"]
