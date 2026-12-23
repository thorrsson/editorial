FROM python:3.12-slim AS build

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src

RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir --upgrade pip \
    && /opt/venv/bin/pip install --no-cache-dir .

FROM python:3.12-slim

RUN useradd --create-home --uid 10001 editorial
COPY --from=build /opt/venv /opt/venv
COPY scripts/entrypoint.sh /usr/local/bin/entrypoint.sh

RUN chmod +x /usr/local/bin/entrypoint.sh \
    && mkdir -p /data/uploads /data/exports /data/config \
    && chown -R editorial:editorial /data

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    EDITORIAL_CONFIG_DIR=/data/config \
    EDITORIAL_UPLOADS=/data/uploads \
    EDITORIAL_EXPORTS=/data/exports

USER editorial
WORKDIR /home/editorial
EXPOSE 8000
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
