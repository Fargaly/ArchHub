"""Build Codex's native fail-closed hook launcher (tools/codex-hook-launcher, std only) into runtime/hooks.

The installer ships runtime/hooks/codex_hook_launcher.exe; workshop_config registers it as Codex's pre-tool hook so a
call is denied, never let through, when the Python hook decision cannot answer (missing interpreter included).
Same toolchain environment as the compiler (strict_check._environment); a static CRT so it needs no runtime DLLs.
"""
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.pipeline.strict_check import CompilerFailure, _environment, node_parameter, node_timeout, rust_root  # noqa: E402

SOURCES = ("tools/codex-hook-launcher/Cargo.toml", "tools/codex-hook-launcher/Cargo.lock",
           "tools/codex-hook-launcher/rust-toolchain.toml", "tools/codex-hook-launcher/src/main.rs")
NAME = "codex_hook_launcher.exe"


def package(root, toolchain_root, target=None):
    root, toolchain_root = Path(root).resolve(), Path(toolchain_root).resolve()
    env = _environment(owner=toolchain_root)
    env.pop("CARGO_ENCODED_RUSTFLAGS", None)
    env["RUSTFLAGS"] = str(node_parameter("compiler_rustflags"))  # the compiler's static-CRT flags, one setting
    cargo = Path(env.get("CARGO_HOME", str(rust_root(toolchain_root) / "cargo"))) / "bin" / "cargo.exe"
    crate = root / "tools" / "codex-hook-launcher"
    target = Path(target) if target else toolchain_root / "tools" / "codex-hook-launcher" / "target"
    # Run in the crate folder: rustup picks the compiler from its rust-toolchain.toml (the exact pinned version).
    rustc = subprocess.run([str(cargo.with_name("rustc.exe")), "-V"], cwd=crate, env=env, capture_output=True, text=True,
                           check=True, timeout=node_timeout()).stdout.strip()
    channel = tomllib.loads((crate / "rust-toolchain.toml").read_text(encoding="utf-8"))["toolchain"]["channel"]
    if not rustc.startswith("rustc %s " % channel):
        raise CompilerFailure("the hook launcher needs Rust %s, the toolchain gave %r" % (channel, rustc))
    for step in ("test", "build"):
        subprocess.run([str(cargo), step, "--release", "--locked", "--offline", "--manifest-path", str(crate / "Cargo.toml"),
                        "--target-dir", str(target)], cwd=crate, env=env, check=True, timeout=node_timeout())
    runtime = root / "runtime" / "hooks"
    runtime.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(target / "release" / NAME, runtime / NAME)
    # runtime/hooks/provenance.json ships with the exe: its executable_sha256 is what repair and drift verify against.
    provenance = {"schema_version": 1, "sources": {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in SOURCES},
                  "executable_sha256": hashlib.sha256((runtime / NAME).read_bytes()).hexdigest(), "rustflags": env["RUSTFLAGS"],
                  "rustc": rustc}
    (runtime / "provenance.json").write_text(json.dumps(provenance, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    return provenance


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True)
    parser.add_argument("--toolchain-root", required=True)
    parser.add_argument("--target-dir")
    args = parser.parse_args(argv)
    try:
        print(json.dumps(package(args.root, args.toolchain_root, args.target_dir), sort_keys=True))
        return 0
    except (CompilerFailure, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f"HOOK LAUNCHER PACKAGE REFUSED: {exc}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
