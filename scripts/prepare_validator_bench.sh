#!/usr/bin/env bash
# Explicit package setup on a fresh Ubuntu 24.04 host. No disk preparation.
set -euo pipefail
case "${1:-}" in
  storage|cpu|both) profile="$1" ;;
  *) echo 'Usage: bash scripts/prepare_validator_bench.sh storage|cpu|both' >&2; exit 2 ;;
esac
if [[ $EUID -eq 0 ]] || ! grep -qx 'ID=ubuntu' /etc/os-release || ! grep -qx 'VERSION_ID="24.04"' /etc/os-release; then
  echo 'Use a non-root account on Ubuntu 24.04.' >&2
  exit 2
fi
cd "$(dirname "$0")/.."
packages=(ca-certificates git python3 util-linux)
if [[ "$profile" != cpu ]]; then packages+=(fio); fi
if [[ "$profile" != storage ]]; then
  packages+=(build-essential clang libclang-dev cmake perl pkg-config protobuf-compiler)
  if ! command -v rustup >/dev/null; then packages+=(rustup); fi
fi
sudo apt-get update
sudo apt-get install -y --no-remove --no-install-recommends "${packages[@]}"
if [[ "$profile" != storage ]]; then
  pin=$(python3 -c 'import tomllib; print(tomllib.load(open("bench/rust-toolchain.toml","rb"))["toolchain"]["channel"])')
  rustup toolchain install "$pin" --profile minimal
  python3 scripts/validator_bench.py check --cpu
fi
if [[ "$profile" != cpu ]]; then /usr/bin/fio --version; fi
