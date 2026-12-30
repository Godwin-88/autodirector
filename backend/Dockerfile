FROM python:3.11-slim

RUN apt-get update && apt-get install -y \
    ffmpeg \
    fonts-dejavu-core \
    curl \
    libcairo2-dev \
    libpango1.0-dev \
    pkg-config \
    python3-dev \
    gcc \
    texlive-latex-extra \
    texlive-fonts-extra \
    dvipng \
    ghostscript \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Install playwright browser binaries (needed for web scraping)
RUN playwright install --with-deps chromium 2>/dev/null || true

# Default command (overridden by Render's startCommand)
# Web: uvicorn main:app --host 0.0.0.0 --port $PORT
# Worker: celery -A workers.celery_app worker --loglevel=info --concurrency=4
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]