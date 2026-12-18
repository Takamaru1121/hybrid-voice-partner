# 1. ビルドステージ（Python依存パッケージのインストール）
FROM python:3.11.11-slim AS builder

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt

# 2. ランタイムステージ（最小権限・必要パッケージのみ）
FROM python:3.11.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -g 10001 appgroup \
    && useradd -u 10001 -g appgroup -s /bin/false appuser

WORKDIR /app

COPY --from=builder /install /usr/local
COPY --chown=appuser:appgroup . /app

USER 10001:10001

EXPOSE 7860
CMD ["python", "app.py"]
