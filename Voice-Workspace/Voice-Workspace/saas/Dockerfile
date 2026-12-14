FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 VOICE_DB=/var/lib/voice-workspace/pilot.sqlite3
WORKDIR /opt/saas
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && groupadd -g 11001 pilot && useradd -u 11001 -g pilot --no-create-home pilot \
    && mkdir -p /var/lib/voice-workspace && chown pilot:pilot /var/lib/voice-workspace
# Every module, the schema and the solution catalog. tests/ and data/ are excluded by .dockerignore.
COPY *.py schema.sql ./
COPY solutions/ solutions/
COPY static/ static/
USER pilot
EXPOSE 8100
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8100/api/health',timeout=3)"
CMD ["python","-m","uvicorn","app:app","--host","0.0.0.0","--port","8100","--no-access-log","--no-proxy-headers"]
