# ReRouter web server.
#   docker build -t rerouter .
#   docker run -p 8050:8050 -v rerouter-data:/data rerouter
# then open http://localhost:8050  (ops page: /ops, health: /healthz, metrics: /metrics)
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8050 \
    RER_DB=/data/rerouter.db \
    RER_CALIBRATION=/data/calibration.json

WORKDIR /srv
COPY requirements-server.txt .
RUN pip install --no-cache-dir -r requirements-server.txt

COPY app app
COPY models models
COPY data data
COPY reports reports
COPY scripts scripts

RUN useradd --create-home rerouter && mkdir -p /data && chown rerouter /data
USER rerouter
VOLUME /data
EXPOSE 8050

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s \
  CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/healthz' % os.environ.get('PORT','8050'), timeout=4)"

# One worker keeps the shared reports and metrics in one process; threads handle many users at once.
CMD gunicorn --chdir app --bind 0.0.0.0:${PORT} --workers 1 --threads 8 --timeout 120 --access-logfile - server:app
