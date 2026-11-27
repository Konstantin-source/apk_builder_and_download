FROM ghcr.io/cirruslabs/flutter:stable

USER root

RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 \
    python3-pip \
    python3-venv \
    git \
    && rm -rf /var/lib/apt/lists/*

RUN python3 -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir fastapi uvicorn

ENV PATH="/opt/venv/bin:${PATH}"

# Ensure git trusts the mounted repo directory
RUN git config --global --add safe.directory /data/repo

# Switch off detached tag onto stable channel, upgrade so Dart SDK >= 3.12.2, then accept licenses
RUN flutter channel stable \
    && flutter upgrade --force \
    && flutter --version \
    && yes | flutter doctor --android-licenses >/dev/null 2>&1 || true

WORKDIR /app
COPY app/ /app/

RUN mkdir -p /data/repo /data/apks /root/.gradle /root/.pub-cache

EXPOSE 8080

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8080"]
