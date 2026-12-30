FROM golang:1.24-bookworm AS builder

WORKDIR /src
COPY go.mod /src/go.mod
COPY cmd /src/cmd
RUN CGO_ENABLED=0 go build -o /out/tradutor ./cmd/tradutor

FROM debian:bookworm-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    ffmpeg \
    pipewire-audio-client-libraries \
    pipewire-bin \
    python3 \
    curl \
    && curl -fsSL https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp -o /usr/local/bin/yt-dlp \
    && chmod a+rx /usr/local/bin/yt-dlp \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /out/tradutor /usr/local/bin/tradutor

ENTRYPOINT ["/usr/local/bin/tradutor"]
