"""Builds the parsers of Firedancer, two of its forks and Ledger's Solana app from pinned source and runs them.

None of these C programs has a package to install, so this fetches the exact commits into .src/.
"""
import base64, json, os, re, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE / ".src"
FD_FOLDERS = ["src/ballet/txn", "src/ballet/ed25519", "src/ballet/sha256", "src/ballet/sha512", "src/ballet/bigint", "src/ballet/fiat-crypto", "src/ballet/base58", "src/util"]
# Keep build paths and output order under the control of the harness.
BINARIES = {
    "firedancer": ("Firedancer", "firedancer-io/firedancer"),
    "harmonic-samba": ("Harmonic Firedancer", "harmonic/samba"),
    "firebam": ("FireBAM", "jito-foundation/firebam"),
    "ledger": ("Ledger Solana app", "LedgerHQ/app-solana"),
}


def parser_pins(pins):
    if not isinstance(pins, dict) or set(pins) != {*BINARIES, "ledger-sdk"}:
        raise ValueError("Unexpected C parser inventory")
    sources, parsers = {}, []
    for binary in (*BINARIES, "ledger-sdk"):
        row = pins[binary]
        if not isinstance(row, dict):
            raise ValueError(f"Invalid C source: {binary}")
        repo, commit = row.get("repo"), row.get("commit")
        if not isinstance(commit, str) or not re.fullmatch("[a-f0-9]{40}", commit):
            raise ValueError(f"Invalid C source pin: {binary}")
        if binary == "ledger-sdk":
            if set(row) != {"repo", "commit"} or repo != "LedgerHQ/ledger-secure-sdk":
                raise ValueError("Invalid Ledger SDK pin")
            sources[binary] = (repo, commit, ["lib_standard_app", "libraries/data"])
            continue
        package, version = row.get("package"), row.get("version")
        if (set(row) != {"repo", "commit", "package", "version"}
                or (package, repo) != BINARIES[binary]
                or not isinstance(version, str) or not re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", version)):
            raise ValueError(f"Invalid C parser: {binary}")
        parsers.append((binary, package, version))
        if binary == "ledger":
            sources["app-solana"] = (repo, commit, ["libsol"])
        else:
            sources[binary] = (repo, commit, FD_FOLDERS)
    # Freeze the source identities of the saved run, including the build-only SDK.
    canonical = json.dumps(pins, sort_keys=True, separators=(",", ":")).encode()
    if sha256(canonical).hexdigest() != (HERE / "pins.sha256").read_text().strip():
        raise ValueError("C parser pins differ from the saved run")
    return sources, tuple(parsers)


SOURCES, PARSERS = parser_pins(json.loads((HERE / "pins.json").read_text()))
FD_PARSERS = [name for name, _, _ in PARSERS if name != "ledger"]
# Stand-ins for device headers: logging does nothing, clearing memory is memset.
SHIM = {
    "os_print.h": "#pragma once\n#define PRINTF(...) ((void) 0)\n",
    "os_utils.h": "#pragma once\n#include <string.h>\n#define explicit_bzero(p, n) memset((p), 0, (n))\n"
    "#define U4BE_ENCODE(b, o, v) do { (b)[(o)] = (v) >> 24; (b)[(o) + 1] = (v) >> 16; (b)[(o) + 2] = (v) >> 8; (b)[(o) + 3] = (v); } while (0)\n",
    "macros.h": "#pragma once\n",
}


def sh(*command, **kw):
    done = subprocess.run([str(c) for c in command], capture_output=True, text=True, **kw)
    if done.returncode: raise SystemExit(f"{' '.join(map(str, command))[:300]}\n{done.stderr[-3000:]}")
    return done.stdout


def fetch(name):
    repo, commit, folders = SOURCES[name]
    folder = SRC / name
    if not (folder / ".git").exists():
        sh("git", "init", "-q", folder)
        sh("git", "-C", folder, "remote", "add", "origin", f"https://github.com/{repo}")
        sh("git", "-C", folder, "sparse-checkout", "set", *folders)
    if subprocess.run(["git", "-C", folder, "rev-parse", "-q", "--verify", "HEAD"], capture_output=True, text=True).stdout.strip() != commit:
        sh("git", "-C", folder, "fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", commit)
        sh("git", "-C", folder, "checkout", "-q", commit)


def build(work):
    # Ask xcrun for the SDK that belongs to the compiler. The default one can be newer than its linker.
    if sys.platform == "darwin": os.environ.setdefault("SDKROOT", sh("xcrun", "--sdk", "macosx", "--show-sdk-path").strip())
    sol, sdk = SRC / "app-solana", SRC / "ledger-sdk"
    for name in FD_PARSERS:
        fd = SRC / name
        sh("cc", "-std=c17", "-O1", "-w", "-DFD_HAS_HOSTED=1", "-I", fd, HERE / "firedancer.c", fd / "src/ballet/txn/fd_txn_parse.c", "-o", work / name)
    for name, text in SHIM.items(): (work / name).write_text(text)
    lib = sol / "libsol"
    files = [f for f in [*lib.glob("*.c"), *lib.glob("mock/*.c")] if not f.name.endswith("_test.c")]
    sh("cc", "-std=gnu11", "-O1", "-w", "-include", work / "os_utils.h", "-I", work, *(f"-I{d}" for d in (lib / "include", lib / "mock", lib, sdk / "lib_standard_app")),
       HERE / "ledger.c", *files, sdk / "lib_standard_app/base58.c", "-o", work / "ledger")


def message_of(wire, fault):
    """The part of a V1 or V2 transaction that gets signed, or None when the fault is outside it."""
    if wire[0] not in (129, 130): return wire[1 + 64 * wire[0]:]  # legacy and V0 start with their signatures
    if fault in ("Unknown signature type", "Public key does not match the address"): return None
    at = 42 + 32 * wire[41] + 4 * int.from_bytes(wire[4:8], "little").bit_count()
    heads = [wire[at + 4 * i:at + 4 * i + 4] for i in range(wire[40])]
    end = at + 4 * len(heads) + sum(h[1] + h[2] + 256 * h[3] for h in heads)
    # The missing or extra byte sits in the signatures, so make the same change to the message.
    return wire[:end - 1] if fault == "Last byte missing" else wire[:end] + b"\0" if fault == "One extra byte at the end" else wire[:end]


def main():
    SRC.mkdir(exist_ok=True)
    with ThreadPoolExecutor() as pool: list(pool.map(fetch, SOURCES))
    wires = json.loads((HERE.parent / "wires.json").read_text())
    vectors = json.loads((HERE.parent / "invalid.json").read_text())["vectors"]
    items = [({"transaction": w["transaction"]}, base64.b64decode(w["wire"]), "") for w in wires]
    items += [({"format": v["format"], "vector": v["name"]}, base64.b64decode(v["wire"]), v["name"]) for v in vectors]
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        build(work)
        for name, sdk, version in PARSERS:
            given = [(i, data if name in FD_PARSERS else message_of(data, fault)) for i, (_, data, fault) in enumerate(items)]
            out = sh(work / name, input="".join(f"{i}\t{d.hex()}\n" for i, d in given if d is not None))
            answers = {}
            expected = {i for i, data in given if data is not None}
            for line in out.splitlines():
                index, verdict, error = line.split("\t")
                i = int(index)
                if i in answers or verdict not in {"accepted", "blind", "refused"}:
                    raise ValueError(f"{sdk}: invalid parser response for input {i}")
                answers[i] = (verdict, error)
            if set(answers) != expected:
                raise ValueError(f"{sdk}: incomplete or unexpected parser responses")
            for i, (row, _, _) in enumerate(items):
                verdict, error = answers.get(i, ("not applicable", ""))
                if "transaction" in row: result = {"result": {"accepted": "ok", "blind": "blind signing"}.get(verdict, "cannot read")}
                else: result = {"refused_by": {"accepted": "nothing", "refused": "read"}.get(verdict, verdict)}
                print(json.dumps({"sdk": sdk, "version": version, **row, **result, "error": error}))


if __name__ == "__main__": main()
