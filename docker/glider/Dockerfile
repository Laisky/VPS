# db . -f ./docker/glider/Dockerfile -t ppcelery/glider:latest
FROM golang:1.24.1-bullseye AS builder

ARG GLIDER_VERSION=v0.16.3
RUN go install github.com/nadoo/glider@${GLIDER_VERSION}

FROM debian:13-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates haveged \
    && update-ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY --from=builder /go/bin/glider /app/glider

COPY docker/glider/entrypoint.sh /app/entrypoint.sh
RUN chmod 0755 /app/entrypoint.sh

ENTRYPOINT ["/app/entrypoint.sh"]
