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
    && apt-get install -y --no-install-recommends libarchive13t64 \
    && rm -rf /var/lib/apt/lists/*

COPY --chmod=0755 hd-browse hd-terminal /usr/local/bin/
COPY LICENSE /usr/share/doc/hemodock-helper/LICENSE

# Stage the exact runtime files in the pinned Ubuntu builder, then copy only
# that root filesystem into an empty runtime image without a shell or package
# manager. Keep the default root user and the helper contract unchanged.
ARG TARGETARCH
RUN set -eu; \
    arch="${TARGETARCH:-$(dpkg --print-architecture)}"; \
    case "$arch" in \
      amd64) triple=x86_64-linux-gnu; loader=/lib64/ld-linux-x86-64.so.2 ;; \
      arm64) triple=aarch64-linux-gnu; loader=/lib/ld-linux-aarch64.so.1 ;; \
      *) echo "Unsupported architecture: $arch" >&2; exit 1 ;; \
    esac; \
    root=/rootfs; \
    install -d -m 0755 \
      "$root/data" "$root/usr/local/bin" "$root/bin" \
      "$root/usr/lib/$triple" "$root/usr/lib/locale" \
      "$root/usr/share/doc/hemodock-helper"; \
    install -m 0755 /usr/local/bin/hd-browse /usr/local/bin/hd-terminal "$root/usr/local/bin/"; \
    install -m 0755 /usr/bin/sleep "$root/bin/sleep"; \
    install -m 0644 /usr/share/doc/hemodock-helper/LICENSE "$root/usr/share/doc/hemodock-helper/LICENSE"; \
    install -D -m 0755 "$(readlink -f "$loader")" "$root$loader"; \
    for lib in libarchive.so.13 libnettle.so.8 libacl.so.1 liblzma.so.5 \
               libzstd.so.1 liblz4.so.1 libbz2.so.1.0 libz.so.1 libxml2.so.2 \
               libicuuc.so.74 libicudata.so.74 libstdc++.so.6 libm.so.6 \
               libgcc_s.so.1 libc.so.6; do \
      install -D -m 0644 "/usr/lib/$triple/$lib" "$root/usr/lib/$triple/$lib"; \
    done; \
    cp -a /usr/lib/locale/C.utf8 "$root/usr/lib/locale/"; \
    for pkg in coreutils libacl1 libarchive13t64 libbz2-1.0 libc6 libgcc-s1 \
               libicu74 liblz4-1 liblzma5 libnettle8t64 libstdc++6 libxml2 \
               libzstd1 zlib1g; do \
      for doc in copyright changelog.Debian.gz; do \
        if [ -f "/usr/share/doc/$pkg/$doc" ]; then \
          install -D -m 0644 "/usr/share/doc/$pkg/$doc" "$root/usr/share/doc/$pkg/$doc"; \
        fi; \
      done; \
    done

FROM scratch
COPY --from=1 /rootfs/ /
LABEL org.opencontainers.image.version="24.04"
ENV PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
ENTRYPOINT ["/usr/local/bin/hd-browse"]
