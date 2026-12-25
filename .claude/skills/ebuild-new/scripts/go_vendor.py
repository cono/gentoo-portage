#!/usr/bin/env python3
"""Build (and optionally publish) the Go vendor tarball for one ebuild.

Gentoo deprecated EGO_SUM; the replacement is a vendor tarball listed in
SRC_URI. This overlay hosts them as assets of one GitHub release, tag
`distfiles`, on the overlay repo itself:

    https://github.com/<owner>/<repo>/releases/download/distfiles/${P}-vendor.tar.xz

Default run (no network writes):
  * downloads the upstream tag tarball named by metadata.xml's github remote-id
  * runs `go mod vendor` in a private GOMODCACHE (every module is checked
    against upstream's go.sum and sum.golang.org; nothing is compiled)
  * packs ${S##*/}/vendor reproducibly into ${P}-vendor.tar.xz
  * copies it into DISTDIR, so `ebuild manifest` and the test build use it
    locally before anything is published
  * prints the go directive for BDEPEND, a license audit of the vendored
    modules, and the SRC_URI line to use

--upload publishes it (creating the release on first use), then downloads it
back and byte-compares. A published file is never replaced: Manifests in
users' trees pin its hash. If contents must change, ship a new name.
"""

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

RELEASE_TAG = "distfiles"


def sh(cmd, **kw):
    kw.setdefault("text", True)
    kw.setdefault("check", True)
    return subprocess.run(cmd, **kw)


def out(cmd, **kw):
    return sh(cmd, stdout=subprocess.PIPE, **kw).stdout.strip()


def overlay_slug(repo: Path) -> str:
    url = out(["git", "-C", str(repo), "remote", "get-url", "origin"])
    m = re.search(r"github\.com[:/]([^/]+/[^/.]+)", url)
    if not m:
        sys.exit(f"origin {url!r} is not a GitHub repo")
    return m.group(1)


def upstream_slug(pkgdir: Path) -> str:
    root = ET.parse(pkgdir / "metadata.xml").getroot()
    for r in root.findall("./upstream/remote-id"):
        if r.get("type") == "github":
            return r.text.strip()
    sys.exit("metadata.xml has no <remote-id type=\"github\">; pass --src-url")


def tag_for(slug: str, pv: str, tag: str | None) -> str:
    for t in ([tag] if tag else [f"v{pv}", pv]):
        r = subprocess.run(["git", "ls-remote", "--exit-code", f"https://github.com/{slug}",
                            f"refs/tags/{t}"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if r.returncode == 0:
            return t
    sys.exit(f"no tag v{pv} or {pv} in {slug}; pass --tag")


def escape_module(path: str) -> str:
    return re.sub(r"[A-Z]", lambda m: "!" + m.group(0).lower(), path)


def classify(text: str) -> str:
    t = " ".join(text.split())
    if "Apache License" in t and "Version 2.0" in t:
        return "Apache-2.0"
    if "Mozilla Public License" in t and "2.0" in t:
        return "MPL-2.0"
    if "Permission is hereby granted, free of charge" in t:
        return "MIT"
    if "Permission to use, copy, modify, and/or distribute" in t or \
       "Permission to use, copy, modify, and distribute" in t:
        return "ISC"
    if "Redistribution and use in source and binary forms" in t:
        return "BSD" if ("endorse or promote" in t) else "BSD-2"
    if "GNU LESSER GENERAL PUBLIC LICENSE" in t:
        return "LGPL-?"
    if "GNU GENERAL PUBLIC LICENSE" in t:
        return "GPL-?"
    if "This is free and unencumbered software released into the public domain" in t:
        return "Unlicense"
    if "CC0" in t or "Creative Commons Zero" in t:
        return "CC0-1.0"
    return "UNKNOWN"


def license_audit(src: Path, modcache: Path):
    """Classify the LICENSE of every module listed in vendor/modules.txt."""
    found = {}
    for line in (src / "vendor" / "modules.txt").read_text().splitlines():
        m = re.match(r"^# (\S+) (v\S+)(?: => (\S+) (v\S+))?$", line)
        if not m:
            continue
        mod, ver = (m.group(3), m.group(4)) if m.group(3) else (m.group(1), m.group(2))
        d = modcache / f"{escape_module(mod)}@{ver}"
        lic = sorted(p for p in d.glob("*") if re.match(r"(?i)^(licen[cs]e|copying)", p.name)) \
            if d.is_dir() else []
        kinds = sorted({classify(p.read_text(errors="replace")) for p in lic}) or ["NO LICENSE FILE"]
        found[f"{mod} {ver}"] = kinds
    return found


def make_tarball(src: Path, out_file: Path, mtime: int):
    """Reproducible: sorted names, fixed owner and mtime."""
    top = src.name
    paths = sorted(p for p in (src / "vendor").rglob("*"))
    with tarfile.open(out_file, "w:xz", preset=9) as tf:
        def add(p: Path):
            ti = tf.gettarinfo(str(p), arcname=f"{top}/{p.relative_to(src)}")
            ti.uid = ti.gid = 0
            ti.uname = ti.gname = "root"
            ti.mtime = mtime
            ti.mode = 0o755 if p.is_dir() or (ti.mode & 0o111) else 0o644
            if p.is_file():
                with p.open("rb") as fh:
                    tf.addfile(ti, fh)
            else:
                tf.addfile(ti)
        add(src / "vendor")
        for p in paths:
            add(p)


def sha512(p: Path) -> str:
    h = hashlib.sha512()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def upload(slug: str, f: Path):
    if subprocess.run(["gh", "release", "view", RELEASE_TAG, "-R", slug],
                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
        sh(["gh", "release", "create", RELEASE_TAG, "-R", slug, "--latest=false",
            "--title", "Distfiles",
            "--notes", "Dependency tarballs (Go vendor/ trees: upstream source only, "
                       "nothing compiled) referenced by SRC_URI of ebuilds in this overlay."])
    assets = out(["gh", "release", "view", RELEASE_TAG, "-R", slug,
                  "--json", "assets", "--jq", ".assets[].name"]).splitlines()
    url = f"https://github.com/{slug}/releases/download/{RELEASE_TAG}/{f.name}"
    if f.name in assets:
        print(f"asset {f.name} already published; not replacing it")
    else:
        sh(["gh", "release", "upload", RELEASE_TAG, str(f), "-R", slug])
    with tempfile.NamedTemporaryFile() as tmp:
        urllib.request.urlretrieve(url, tmp.name)
        if sha512(Path(tmp.name)) != sha512(f):
            sys.exit(f"PUBLISHED ASSET DIFFERS from {f}: the Manifest digest will not "
                     f"match for users. Do not push; pick a new file name.")
    print(f"published and verified: {url}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("ebuild", type=Path)
    ap.add_argument("--tag", help="upstream git tag (default: v${PV}, then ${PV})")
    ap.add_argument("--src-url", help="source tarball URL instead of the GitHub tag archive")
    ap.add_argument("--upload", action="store_true",
                    help="publish to the overlay's 'distfiles' release (do this only "
                         "after the test build passed, right before pushing)")
    ap.add_argument("--keep", action="store_true", help="keep the work dir")
    args = ap.parse_args()

    ebuild = args.ebuild.resolve()
    pkgdir = ebuild.parent
    pn = pkgdir.name
    pf = ebuild.stem
    pv = re.sub(r"-r\d+$", "", pf[len(pn) + 1:])
    p = f"{pn}-{pv}"
    repo = Path(out(["git", "-C", str(pkgdir), "rev-parse", "--show-toplevel"]))
    distdir = Path(out(["portageq", "distdir"]) or "/var/cache/distfiles")
    tarname = f"{p}-vendor.tar.xz"
    slug = overlay_slug(repo)

    if args.upload:
        f = distdir / tarname
        if not f.is_file():
            sys.exit(f"{f} missing: run without --upload first")
        upload(slug, f)
        return

    work = Path(tempfile.mkdtemp(prefix=f"go-vendor.{p}."))
    try:
        if args.src_url:
            url = args.src_url
        else:
            up = upstream_slug(pkgdir)
            url = f"https://github.com/{up}/archive/refs/tags/{tag_for(up, pv, args.tag)}.tar.gz"
        print(f"source: {url}")
        srcball = work / "src.tar.gz"
        urllib.request.urlretrieve(url, srcball)
        with tarfile.open(srcball) as tf:
            tf.extractall(work / "src", filter="data")
        (src,) = [d for d in (work / "src").iterdir() if d.is_dir()]
        if (src / "vendor").is_dir():
            print("upstream already ships vendor/: no tarball needed, plain "
                  "`inherit go-module` is enough")
            return
        gomod = (src / "go.mod").read_text()
        modcache = work / "gomod"
        env = dict(os.environ, GOMODCACHE=str(modcache), GOFLAGS="-mod=mod -modcacherw",
                   GOTOOLCHAIN="local", GOWORK="off", GOPROXY="https://proxy.golang.org",
                   GOSUMDB="sum.golang.org")
        r = subprocess.run(["go", "mod", "vendor"], cwd=src, env=env, text=True,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if r.returncode:
            sys.exit("`go mod vendor` failed:\n" + r.stdout[-3000:])
        if (src / "go.mod").read_text() != gomod:
            sys.exit("`go mod vendor` changed go.mod: upstream's go.mod is untidy; "
                     "investigate before vendoring")
        mtime = int(srcball.stat().st_mtime)
        with tarfile.open(srcball) as tf:
            mtime = max((m.mtime for m in tf.getmembers()), default=mtime)
        tarball = work / tarname
        make_tarball(src, tarball, mtime)
        shutil.copy2(tarball, distdir / tarname)

        godir = re.search(r"^go (\S+)", gomod, re.M)
        lic = license_audit(src, modcache)
        kinds = sorted({k for v in lic.values() for k in v})
        odd = {m: k for m, k in lic.items() if any(x in ("UNKNOWN", "NO LICENSE FILE") or "?" in x for x in k)}

        print(f"\ntarball: {distdir / tarname}  ({tarball.stat().st_size // 1024} KiB, "
              f"top dir {src.name}/vendor)")
        if src.name != p:
            print(f"NOTE: top dir is {src.name}, not ${{P}}={p}: the ebuild needs "
                  f'S="${{WORKDIR}}/{src.name}"')
        print(f"\nSRC_URI+=\" https://github.com/{slug}/releases/download/{RELEASE_TAG}/"
              f"${{P}}-vendor.tar.xz\"")
        if godir:
            print(f'BDEPEND=">=dev-lang/go-{godir.group(1)}"   # from go.mod `go {godir.group(1)}`')
        print(f"\nvendored modules: {len(lic)}; licenses seen: {' '.join(kinds)}")
        print(f'LICENSE+=" {" ".join(k for k in kinds if k not in ("UNKNOWN", "NO LICENSE FILE"))}"')
        if odd:
            print("\nneeds a manual license look (open the module's LICENSE/README):")
            for m, k in sorted(odd.items()):
                print(f"  {m}: {', '.join(k)}")
        print("\nnext: run `ebuild ... manifest`, then the ebuild-test script; "
              "publish with --upload only right before pushing.")
    finally:
        if args.keep:
            print(f"work dir kept: {work}")
        else:
            subprocess.run(["chmod", "-R", "u+w", str(work)], stderr=subprocess.DEVNULL)
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
