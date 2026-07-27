# songserver3 — python + ffmpeg + deno (yt-dlp's JS challenge runtime)
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    DENO_INSTALL=/usr/local

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg curl ca-certificates unzip \
 && rm -rf /var/lib/apt/lists/*

# Deno: required by modern yt-dlp (EJS) to solve YouTube JS challenges headlessly
RUN curl -fsSL https://deno.land/install.sh | sh -s -- -y --no-modify-path \
 && deno --version

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py entrypoint.sh ./
RUN chmod +x entrypoint.sh

ENV PORT=10000
EXPOSE 10000
CMD ["./entrypoint.sh"]
