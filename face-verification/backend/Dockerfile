FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DEFAULT_TIMEOUT=120 PIP_RETRIES=10
WORKDIR /srv

# compiler is needed to build insightface; libglib is needed by OpenCV
#RUN apt-get update \
# && apt-get install -y --no-install-recommends build-essential libglib2.0-0 \
# && rm -rf /var/lib/apt/lists/*
RUN sed -i \
    -e 's|http://deb.debian.org/debian-security|https://security.debian.org/debian-security|g' \
    -e 's|https://deb.debian.org/debian-security|https://security.debian.org/debian-security|g' \
    -e 's|http://deb.debian.org/debian|http://debian.mirror.net.in/debian|g' \
    -e 's|https://deb.debian.org/debian|http://debian.mirror.net.in/debian|g' \
    /etc/apt/sources.list.d/debian.sources \
 && apt-get update \
 && apt-get install -y --no-install-recommends build-essential libglib2.0-0 \
 && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install numpy cython \
 && pip install --no-build-isolation insightface \
 && pip install -r requirements.txt

COPY app ./app

EXPOSE 8000
# one worker: the face model is large and is loaded once per process
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
