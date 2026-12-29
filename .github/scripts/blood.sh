#!/usr/bin/env bash
# Source on Ubuntu 24.04, on the native runner for each architecture.
set -euo pipefail
version=0.0.25
case $(uname -m) in
  x86_64) arch=x86_64; digest=0c5e90877eda2a174500dbe02f37b35b0c5e771a7e60919b3eb42cb517fd7e84 ;;
  aarch64) arch=arm64; digest=68a0dd09f4386ee8a39c4120857e015fc94afa1830ca98341bb7a0fb294b2249 ;;
  *) exit 1 ;;
esac
sdk=$(mktemp -d)
url=https://github.com/anomalyco/blood/releases/download/v$version
asset="blood-$version-linux-$arch.tar.gz"
archive="$sdk/$asset"
cached="${BLOOD_SDK_DOWNLOAD_DIR:-$sdk}/$asset"
if [[ -f $cached ]] && printf '%s  %s\n' "$digest" "$cached" | sha256sum -c --status; then
  archive=$cached
else
  curl --retry 3 -fsSL "$url/$asset" -o "$archive"
  printf '%s  %s\n' "$digest" "$archive" | sha256sum -c -
  if [[ $cached != "$archive" ]]; then
    install -D -m 0644 "$archive" "$cached"
  fi
fi
tar xzf "$archive" -C "$sdk"
export PATH="$sdk:/usr/lib/llvm-18/bin:$PATH" BLOOD_CPU=generic
export BLOOD_CC=/usr/bin/clang-18 BLOOD_CACHE_DIR="$HOME/.cache/blood"
mkdir -p -m 700 "$BLOOD_CACHE_DIR"
chmod 700 "$BLOOD_CACHE_DIR"
blood --version
blood pkg fetch
