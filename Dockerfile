FROM python:3.11-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    AIAGG_PORT=8080 \
    AIAGG_HOST=0.0.0.0

COPY app ./app

EXPOSE 8080
CMD ["python", "-m", "app.server"]
