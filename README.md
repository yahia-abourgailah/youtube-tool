# Egyptian ASR Dataset Builder

A web application for creating large-scale Egyptian Arabic ASR datasets from YouTube videos.

## Features
- **Channel Monitoring**: Automatically fetch all videos from specified YouTube channels.
- **Audio Extraction**: Download high-quality audio using `pytubefix`.
- **AI Transcription**: High-accuracy Egyptian Arabic transcription using a configurable external ASR service.
- **Automatic Pipeline**: Download → split → transcribe runs without manual steps. Newly split videos are queued automatically, missed/failed chunks are swept up, and failed or orphaned downloads are retried with safeguards.
- **VAD Filtering**: Intelligent **Voice Activity Detection** to remove non-speech chunks.
- **Transcript Alignment**: Optional download of existing Arabic YouTube captions for reference (disabled by default; the ASR service is the source of transcripts).
- **Intelligent Splitting**: Silence-based audio splitting using `pydub` and VAD.
- **Slack Notifications**: Real-time alerts for system status, errors, and daily summaries.
- **Dataset Export**: Create HuggingFace-compatible datasets (Arrow/Parquet), optionally with train/validation/test splits, a JSON manifest, and a one-click zip download. Exports run fully locally and only push to the Hub when a repo and token are provided.
- **Dataset QA**: Read-only quality report that flags missing audio, empty/short/non-Arabic transcripts, implausible speech rates and duplicate transcripts.
- **Safe Cleanup**: Delete individual videos or whole channels (database rows, chunks, transcripts and files) and prune raw source audio without touching processed chunks.
- **Provenance & Retention**: Store ASR model/version/language/confidence per chunk, keep `.txt` transcript sidecars, and automatically prune old activity logs.
- **Modern UI**: Dark-themed dashboard with real-time progress tracking.

## Technical Stack
- **Backend**: FastAPI, SQLAlchemy (**PostgreSQL** via PgBouncer), Celery, Redis.
- **Frontend**: React, TypeScript, Vite, Vanilla CSS.
- **Processing**: Pydub, Librosa, Pytubefix, external ASR API.

## Setup

### Prerequisites
- Docker and Docker Compose
- A reachable external ASR service (see `ASR_ENDPOINT`)
- HuggingFace Token (optional, only for Hub export)
- Slack Webhook URL (optional, for notifications)

### Installation
1. Clone the repository.
2. Create a `.env` file from `.env.example`:
   ```bash
   cp .env.example .env
   ```
3. Update `.env` with your credentials:
   - `DATABASE_URL`: Postgres URL with the psycopg driver (`postgresql+psycopg://...`). PgBouncer runs in transaction mode, so prepared statements are disabled in `backend/app/database.py`.
   - `DATA_DIR`: host directory mounted at `/app/data` (audio, chunks, exports, `settings.json`).
   - `ASR_ENDPOINT`, `ASR_API_KEY`, `ASR_API_SECRET`: external transcription service.
   - `HF_TOKEN`: only needed to push exports to the Hub.
   - `SLACK_WEBHOOK_URL`: optional notifications.
   - `SESSION_COOKIE_SECURE`: set to `true` when the UI is served over HTTPS. Users log in with email and password; see **Users and roles** below.
   - `CORS_ORIGINS`: comma-separated frontend origins.
4. Start the application:
   ```bash
   docker-compose up --build
   ```
   The `app` container runs `alembic upgrade head` before starting, so schema
   changes are applied automatically. Set `RUN_MIGRATIONS=false` to skip this.

### Usage
- Access the UI at `http://localhost:5173`.
- Upload a `.txt` file with channel URLs in the "Channels" tab.
- Monitor progress in the "Videos" tab.
- Browse and preview chunks in the "Chunks" tab.
- Use the "Transcribe" feature to generate accurate text for your chunks.
  Transcription is automatic by default (toggle it in Settings); the Transcribe
  page is still available for manual or forced re-runs.
- Failed downloads and orphaned pending videos are retried automatically
  (toggle it in Settings). User-stopped videos and bot-detection pauses are
  never retried, and each video is capped at a few automatic rounds.
- Export your dataset in the "Export" tab. You can optionally split each channel
  subset into train/validation/test files; the download bundles all Parquet
  files with `hf_dataset_manifest.json`.
- Review dataset quality in the "QA" tab before exporting.

### Local Setup (Without Docker)

If you prefer to run the application without Docker, follow these steps:

#### 1. Prerequisites
- **Python 3.10+**: Install from [python.org](https://www.python.org/).
- **Node.js 20+**: Install from [nodejs.org](https://nodejs.org/).
- **PostgreSQL**: or SQLite for quick local runs.
- **Redis Server**: Required for Celery. 
  - Mac: `brew install redis`
  - Linux: `sudo apt install redis-server`
  - Windows: Use [Redis on WSL](https://learn.microsoft.com/en-us/windows/wsl/tutorials/wsl-database#install-redis).

#### 2. Backend Setup
1. Navigate to the backend directory:
   ```bash
   cd backend
   ```
2. Setup environment and install dependencies using **uv**:
   ```bash
   uv venv
   source .venv/bin/activate  # On Windows: .venv\Scripts\activate
   uv pip install -r requirements.txt
   ```
3. Start Redis (in a separate terminal):
   ```bash
   redis-server
   ```
4. Start the Celery worker (in a separate terminal, ensure REDIS_URL is set):
   ```bash
   export REDIS_URL="redis://localhost:6379/0"
   # Make sure your .env is loaded or variables are set
   uv run celery -A app.celery_app worker --loglevel=info
   ```
   For the periodic auto-transcription sweep, also start Celery Beat:
   ```bash
   uv run celery -A app.celery_app beat --loglevel=info
   ```
   (Docker Compose starts a `celery-beat` service automatically.)
5. Apply database migrations, then start the FastAPI server:
   ```bash
   uv run alembic upgrade head
   uv run uvicorn app.main:app --reload
   ```

#### 3. Frontend Setup
1. Navigate to the frontend directory:
   ```bash
   cd frontend
   ```
2. Install dependencies:
   ```bash
   npm install
   ```
3. Start the development server:
   ```bash
   npm run dev
   ```

## Users and roles
Everyone signs in with email and password. Sessions last `SESSION_TTL_HOURS`
(default 12) and live in Redis.

| Role | Can |
|------|-----|
| viewer | read everything: dashboard, videos, chunks, logs, QA, settings |
| operator | also add channels, retry/stop/transcribe, edit and trim transcripts, export |
| admin | also delete videos/channels/chunks, prune files and logs, reset completed videos, change settings, manage users |

Create the first admin (also resets an admin's password if you get locked out):

```bash
docker compose exec app python -m app.cli create-admin you@example.com
```

Admins add more users and change roles under **Users** in the UI. There is
no password-reset email; an admin sets a new password instead.

## Project Structure
- `backend/`: FastAPI application, Celery tasks, Alembic migrations and the external ASR client.
- `frontend/`: React application.
- `data/`: Local storage for audio, transcript sidecars, settings and exports (ignored by git).
- `logs/`: Error logs (ignored by git).

Chunk audio is stored under
`data/channels/<channel_id>/videos/<youtube_id>/`, with a matching `.txt`
transcript sidecar written whenever a chunk is transcribed or edited.

## Database Migrations
Alembic is the schema authority; the app no longer calls `create_all()`.
Migrations are idempotent, so they also work on databases created before
Alembic was introduced (the existing tables/columns are detected and skipped).

```bash
cd backend
alembic upgrade head          # apply
alembic current               # show current revision
alembic revision --autogenerate -m "describe change"
```

Docker Compose runs `alembic upgrade head` automatically before the API starts.
For a local setup, run it manually before `uvicorn` (see above).


## Tests
Backend unit tests cover path resolution, CSV formula neutralization and QA
classification. They only need `pytest` (no database or ASR service):

```bash
pip install pytest
pytest backend/tests -q
```

The optional ASR smoke script is configured with environment variables:

```bash
ASR_TEST_AUDIO_DIR=/path/to/chunks python test_endpoints.py
```
