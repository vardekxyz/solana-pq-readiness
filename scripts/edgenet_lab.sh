#!/usr/bin/env bash
# The default path uses only saved inputs. It never invokes the faucet.
set -euo pipefail
umask 077
unset CDPATH
if [[ $# -lt 1 || $# -gt 2 || -z "$1" || ( $# == 2 && "$2" != --rpc ) ]]; then
  echo 'usage: bash scripts/edgenet_lab.sh NEW_OUTPUT_DIRECTORY [--rpc]' >&2
  exit 2
fi
if [[ ${2:-} == --rpc && ! ${EDGENET_SAMPLES:-1} =~ ^([1-9]|1[0-2])$ ]]; then
  echo 'EDGENET_SAMPLES must be 1 through 12' >&2
  exit 2
fi
root=$(cd "$(dirname "$0")/.." && pwd -P)
parent=$(cd -- "$(dirname -- "$1")" && pwd -P)
out=$parent/$(basename -- "$1")
case "$out/" in
  "$root/"*) echo 'choose a private directory outside the checkout' >&2; exit 2 ;;
esac
mkdir -- "$out"
cd "$root"
export npm_config_offline=true
pnpm -s edgenet:test > "$out/tests.log" 2>&1
python3 replay/edgenet_adoption.py --out "$out/adoption.json"
python3 compat/run.py --boundaries > "$out/boundaries.log"
node compat/js/payment.mjs > "$out/payment.log"
mode=offline
if [[ ${2:-} == --rpc ]]; then
  mode=rpc
  node node_modules/.cache/current-edgenet/scripts/current-edgenet-cli.js \
    --compare-versions --compare-status-history --compare-kit-status > "$out/receipts.json"
  node replay/edgenet_lab.mjs --rpc "${EDGENET_SAMPLES:-1}" > "$out/lab.json"
fi
python3 - "$out" "$mode" <<'PY'
import hashlib, json, pathlib, sys
out = pathlib.Path(sys.argv[1])
files = ["tests.log", "adoption.json", "boundaries.log", "payment.log"]
if sys.argv[2] == "rpc":
    files.extend(["receipts.json", "lab.json"])
    receipts, lab = [json.loads((out / f).read_bytes()) for f in files[-2:]]
    if (receipts["genesis"], receipts["slot"], receipts["blockhash"]) != (
        lab["genesis"], lab["reference"]["slot"], lab["reference"]["blockhash"]
    ):
        raise SystemExit("Edgenet reference mismatch")
lines = []
for name in files:
    data = (out / name).read_bytes()
    if not data:
        raise SystemExit(f"empty output: {name}")
    lines.append(f"{hashlib.sha256(data).hexdigest()}  {name}\n")
temporary = out / ".checksums.tmp"
with temporary.open("x") as f:
    f.writelines(lines)
temporary.replace(out / "SHA256SUMS")
PY
