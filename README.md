# TNG Video Web Server

Mobile-friendly FastAPI web UI and API for searching, previewing, streaming, scraping, and downloading videos from `videos.json`.

## Run Locally

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python3 server.py
```

Open `http://localhost:8000` (or `http://<your-lan-ip>:8000` from your phone on the same Wi-Fi).

## Deploy on a VPS

### Option 1: Docker

```bash
docker build -t tng-server .
mkdir -p data/downloads
cp videos.json data/videos.json

docker run -d \
  --name tng-server \
  --restart unless-stopped \
  -p 8000:8000 \
  -v "$(pwd)/data:/data" \
  -e APP_USERNAME=admin \
  -e APP_PASSWORD=choose-a-strong-password \
  tng-server
```

### Option 2: Python + `systemd`

1. Install dependencies in a venv on your VPS:
   ```bash
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```
2. Run with `uvicorn`:
   ```bash
   APP_USERNAME=admin APP_PASSWORD=strongpass .venv/bin/uvicorn server:app --host 0.0.0.0 --port 8000
   ```
3. Put **Tailscale** or a reverse proxy (**Caddy** / **Nginx** with HTTPS) in front of port `8000` when exposing it outside your local network.

## Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `APP_HOST` | `0.0.0.0` | Bind address |
| `APP_PORT` | `8000` | Listen port |
| `VIDEOS_FILE` | `./videos.json` | Path to catalog JSON |
| `DOWNLOADS_DIR` | `./downloads` | Directory for `.mp4` files |
| `DOWNLOAD_WORKERS` | `2` | Concurrent download jobs |
| `DOWNLOAD_CONNECTIONS` | `4` | Parallel byte-range connections per download |
| `APP_USERNAME` / `APP_PASSWORD` | _(unset)_ | Optional HTTP Basic Auth credentials |
