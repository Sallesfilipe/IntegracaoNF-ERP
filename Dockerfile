FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

RUN pip install --no-cache-dir "Flask>=3.0" "gunicorn>=22"
COPY nfe_bridge ./nfe_bridge
COPY config ./config
COPY examples ./examples

RUN useradd --create-home --uid 10001 bridge && mkdir -p /app/data && chown bridge /app/data
USER bridge

EXPOSE 8080
HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health')"
# One worker: the demo ERP lives in memory. A real ERP gateway allows more.
CMD ["gunicorn", "--bind", "0.0.0.0:8080", "--workers", "1", "--threads", "4", "nfe_bridge.wsgi:app"]
