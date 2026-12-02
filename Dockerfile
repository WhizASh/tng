FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY scrape_videos.py download_videos.py server.py ./
COPY static ./static

ENV APP_HOST=0.0.0.0 \
    APP_PORT=8000 \
    VIDEOS_FILE=/data/videos.json \
    DOWNLOADS_DIR=/data/downloads

VOLUME ["/data"]
EXPOSE 8000

CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8000"]
