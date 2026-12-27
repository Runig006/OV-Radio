# The web app is built apart: only its dist goes into the image
FROM node:24-slim AS frontend
WORKDIR /build
COPY frontend/package.json ./
RUN npm install
COPY frontend/ ./
RUN npm run build

FROM python:3.15-slim
WORKDIR /app

# PyAV brings its own FFmpeg libraries; yt-dlp, deno and the ffmpeg binaries are downloaded by the youtube module into
# modules/youtube/bin, which has to be a volume. deno keeps its cache there too, so the server of the PO tokens is installed once
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    OV_RADIO_FRONTEND_DIR=frontend/dist \
    DENO_DIR=/app/modules/youtube/bin/deno-cache

COPY requirements.txt requirements-s3.txt ./
COPY modules/local/requirements.txt modules/local/requirements.txt
COPY modules/mcp/requirements.txt modules/mcp/requirements.txt
COPY modules/sendspin/requirements.txt modules/sendspin/requirements.txt
COPY modules/youtube/requirements.txt modules/youtube/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt -r requirements-s3.txt -r modules/local/requirements.txt \
    -r modules/mcp/requirements.txt -r modules/sendspin/requirements.txt -r modules/youtube/requirements.txt

COPY alembic.ini ./
COPY migrations migrations
COPY ov_radio ov_radio
COPY modules modules
COPY --from=frontend /build/dist frontend/dist

EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn ov_radio.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips '*'"]
