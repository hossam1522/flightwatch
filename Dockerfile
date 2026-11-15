# Small, dependency-free image: the package is pure standard library.
FROM python:3.13-alpine

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir . && rm -rf /app/src

RUN adduser -D -u 10001 watcher && mkdir -p /data && chown watcher /data
USER watcher
WORKDIR /data

# Mount a directory with your config.toml at /data:
#   docker run --rm -v "$PWD:/data" --env-file .env flightwatch check
ENTRYPOINT ["flightwatch"]
CMD ["check"]
