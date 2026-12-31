FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# --chmod: the app runs as uid 10001; build-context file modes must not
# leak into the image (e.g. a checkout pulled under umask 077 gives 600
# files the app cannot read, index.html included).
COPY --chmod=755 backend ./backend
COPY --chmod=644 index.html ./index.html
COPY --chmod=755 assets ./assets

RUN useradd --system --no-create-home --uid 10001 recooka
USER recooka

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=4)"

CMD ["uvicorn", "backend.app:app", "--host", "0.0.0.0", "--port", "8080"]
