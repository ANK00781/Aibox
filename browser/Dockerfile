# Playwright image ships Chromium + system deps; we pin the matching Python binding.
FROM mcr.microsoft.com/playwright/python:v1.44.0-jammy

WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    AIAGG_WORKER_PORT=8090 \
    AIAGG_WORKER_HOST=0.0.0.0 \
    AIAGG_HEADLESS=1

# Make sure the Python binding matches the image's browser binaries and is
# installed for the same `python` used at runtime.
RUN python -m pip install --no-cache-dir "playwright==1.44.0"

COPY app ./app

EXPOSE 8090
CMD ["python", "-m", "app.browser.worker"]
