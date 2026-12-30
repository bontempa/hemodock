# Ubuntu base does not ship a CA bundle; bootstrap HTTPS for signed APT snapshots.
FROM alpine:3.23.2@sha256:865b95f46d98cf867a156fe4a135ad3fe50d2056aa3f25ed31662dff6da4eb62 AS trust
FROM ubuntu:noble-20261214@sha256:541f4bc68ba6724c7bbf055e3f8e9fd1be134f690a5521a22e7904249ed82f09

COPY --from=trust /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/ca-certificates.crt

# Freeze the signed Ubuntu package inputs as well as the base image.
RUN printf '%s\n' 'deb [check-valid-until=no signed-by=/usr/share/keyrings/ubuntu-archive-keyring.gpg] https://snapshot.ubuntu.com/ubuntu/20261229T000000Z/ noble main' \
    'deb [check-valid-until=no signed-by=/usr/share/keyrings/ubuntu-archive-keyring.gpg] https://snapshot.ubuntu.com/ubuntu/20261229T000000Z/ noble-updates main' \
    'deb [check-valid-until=no signed-by=/usr/share/keyrings/ubuntu-archive-keyring.gpg] https://snapshot.ubuntu.com/ubuntu/20261229T000000Z/ noble-security main' \
    > /etc/apt/sources.list.d/hemodock.list \
    && rm /etc/apt/sources.list.d/ubuntu.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl openssl zlib1g \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -m 0700 -o 10001 -g 10001 /state

WORKDIR /app
COPY --chmod=0755 hemodock entrypoint /app/
COPY LICENSE SOURCE_REVISION /app/
ENV HOME=/state
USER 10001:10001
EXPOSE 9121
ENTRYPOINT ["/app/entrypoint"]
