FROM python:3.14-alpine

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY ./hype /app/hype

# Run as an unprivileged user. /app/secrets must stay writable because the
# bot stores its per-instance client credentials there. The config directory
# is mounted at runtime and is never baked into the image.
RUN addgroup -g 1000 hype \
    && adduser -D -u 1000 -G hype hype \
    && mkdir -p /app/config /app/secrets \
    && chown -R hype:hype /app/config /app/secrets

USER hype

VOLUME /app/config

ENTRYPOINT ["python", "-m", "hype"]
