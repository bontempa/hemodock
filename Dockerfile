FROM ubuntu:24.04

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -m 0700 -o 10001 -g 10001 /state

WORKDIR /app
COPY --chmod=0755 hemodock entrypoint /app/
COPY LICENSE SOURCE_REVISION /app/
ENV HOME=/state
USER 10001:10001
EXPOSE 9121
ENTRYPOINT ["/app/entrypoint"]
