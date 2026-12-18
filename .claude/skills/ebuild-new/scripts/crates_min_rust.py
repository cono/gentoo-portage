#!/usr/bin/env python3
"""Minimum Rust version needed by the crates in an ebuild's CRATES list.

Top-level Cargo.toml often sets no `rust-version`, while a dependency does:
cargo then fails on an older rustc with an unhelpful error. This reads every
`name@version` in CRATES, opens DISTDIR/name-version.crate (pycargoebuild or
`ebuild manifest` has already fetched them) and reports the highest
`rust-version`, plus crates on edition 2024 (needs rustc 1.85+).

Prints the RUST_MIN_VER line to use, or nothing-to-do.
"""

import re
import subprocess
import sys
import tarfile
import tomllib
from pathlib import Path


def vkey(v):
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3]) + (0,) * (3 - len(re.findall(r"\d+", v)[:3]))


def main():
    if len(sys.argv) != 2:
        sys.exit(f"usage: {sys.argv[0]} CAT/PN/PN-VER.ebuild")
    text = Path(sys.argv[1]).read_text()
    m = re.search(r'^CRATES="(.*?)"', text, re.M | re.S)
    if not m:
        sys.exit("no CRATES=\"...\" in the ebuild")
    crates = m.group(1).split()
    distdir = Path(subprocess.run(["portageq", "distdir"], text=True,
                                  capture_output=True).stdout.strip() or "/var/cache/distfiles")
    need = []       # (version, crate, why)
    missing = []
    for c in crates:
        name, ver = c.rsplit("@", 1)
        f = distdir / f"{name}-{ver}.crate"
        if not f.is_file():
            missing.append(c)
            continue
        with tarfile.open(f) as tf:
            try:
                data = tf.extractfile(f"{name}-{ver}/Cargo.toml").read()
            except KeyError:
                continue
        pkg = tomllib.loads(data.decode(errors="replace")).get("package", {})
        rv = pkg.get("rust-version")
        if isinstance(rv, str):
            need.append((rv, c, f"rust-version = {rv}"))
        if pkg.get("edition") == "2024":
            need.append(("1.85.0", c, "edition 2024"))
    if missing:
        print(f"not in {distdir} (run `ebuild ... manifest` first): {' '.join(missing[:10])}"
              + (" ..." if len(missing) > 10 else ""))
    if not need:
        print("no crate declares a rust-version or uses edition 2024: no RUST_MIN_VER needed")
        return
    need.sort(key=lambda t: vkey(t[0]), reverse=True)
    top = need[0][0]
    top = ".".join((top.split(".") + ["0", "0"])[:3])
    print("highest requirements:")
    for v, c, why in need[:8]:
        print(f"  {c:40} {why}")
    print(f'\nRUST_MIN_VER="{top}"   # put it before `inherit cargo`')


if __name__ == "__main__":
    main()
