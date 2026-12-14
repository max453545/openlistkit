FROM mirror.gcr.io/library/golang:1.24-alpine AS builder

WORKDIR /src

RUN apk add --no-cache ca-certificates git

COPY go.mod go.sum ./
RUN GOTOOLCHAIN=local go mod download

COPY . .
RUN GOTOOLCHAIN=local CGO_ENABLED=0 GOOS=linux go build -trimpath -ldflags="-s -w" -o /out/mail-worker ./cmd/worker && \
    GOTOOLCHAIN=local CGO_ENABLED=0 GOOS=linux go build -trimpath -ldflags="-s -w" -o /out/vaultcli ./cmd/vaultcli

FROM mirror.gcr.io/library/alpine:3.21

RUN apk add --no-cache ca-certificates tzdata && \
    addgroup -S app && adduser -S -G app app

COPY --from=builder /out/mail-worker /usr/local/bin/mail-worker
COPY --from=builder /out/vaultcli /usr/local/bin/vaultcli

USER app
EXPOSE 8081

ENTRYPOINT ["/usr/local/bin/mail-worker"]
