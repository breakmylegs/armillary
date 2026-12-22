# Armillary server. Pin the base image by digest in production.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends zstd tar && rm -rf /var/lib/apt/lists/*
COPY server.py store.py getgames.py catalogue.py quiet.py retro.py /app/
COPY web/ /app/web/
USER 1000:1000
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD python3 -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=4).status == 200 else 1)"
CMD ["python3", "-u", "/app/server.py"]
