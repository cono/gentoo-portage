#!/usr/bin/env python3
"""Compare a package of this overlay with its GitHub upstream.

  upstream.py CAT/PN              newest local vs newest upstream release
  upstream.py --all [--json]      same, for every package of the overlay
  upstream.py CAT/PN --diff       what changed upstream between the newest local
                                  version and the newest release (or --from/--to),
                                  limited to what an ebuild cares about: build
                                  system, dependency manifests, toolchain minimums,
                                  installed assets, licenses, plus release notes.

Reads <remote-id type="github"> from metadata.xml and uses `gh api`. Where the
API is not usable (no gh, or a cloud session limited to its own repositories)
it falls back to plain git: tags instead of releases, and changelog files
instead of release notes. Packages that are not on GitHub are in SOURCES.

States: UP-TO-DATE, LOCAL-AHEAD, NEWER-UPSTREAM (bump it), SKIPPED (newer
upstream, but the ebuild has RESTRICT="fetch": a person must download the file
first), UNKNOWN (the check failed).
"""

import argparse
import base64
import json
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

# Files whose change usually means the ebuild must change too.
RELEVANT = [
    r"(^|/)go\.(mod|sum)$", r"(^|/)Cargo\.(toml|lock)$", r"(^|/)rust-toolchain(\.toml)?$",
    r"(^|/)meson\.build$", r"(^|/)meson[._]options(\.txt)?$", r"(^|/)CMakeLists\.txt$",
    r"\.cmake$", r"(^|/)configure\.(ac|in)$", r"(^|/)Makefile(\.am|\.in)?$",
    r"(^|/)(pyproject\.toml|setup\.(py|cfg)|requirements.*\.txt)$",
    r"(^|/)package(-lock)?\.json$", r"(^|/)(LICENSE|COPYING|NOTICE)[^/]*$",
    r"\.desktop(\.in)?$", r"\.service(\.in)?$", r"(^|/)completions?/", r"\.(1|5|8)(\.md)?$",
    r"(^|/)\.goreleaser\.ya?ml$", r"(^|/)\.github/workflows/release",
]
# Show the full patch for these (small, high signal).
SHOW_PATCH = [r"(^|/)go\.mod$", r"(^|/)Cargo\.toml$", r"(^|/)meson\.build$",
              r"(^|/)meson[._]options(\.txt)?$", r"(^|/)CMakeLists\.txt$",
              r"(^|/)configure\.ac$", r"(^|/)pyproject\.toml$", r"(^|/)rust-toolchain",
              r"(^|/)\.goreleaser\.ya?ml$", r"(^|/)(LICENSE|COPYING)[^/]*$"]


CHANGELOG = r"^(CHANGELOG|CHANGES|NEWS|RELEASE_NOTES|Changes)[^/]*$"


class Unavailable(Exception):
    """An upstream could not be asked."""


def fetch(url):
    try:
        with urllib.request.urlopen(url, timeout=60) as r:
            return r.read().decode(errors="replace")
    except OSError as e:
        raise Unavailable(f"{url}: {e}")


def claude_desktop():
    """Newest version published for both arches, as bump.sh picks it."""
    base = "https://downloads.claude.ai/claude-desktop/apt/stable/dists/stable/main"
    both = set.intersection(*(
        set(re.findall(r"^Version: (\S+)", fetch(f"{base}/binary-{a}/Packages"), re.M))
        for a in ("amd64", "arm64")))
    return max(both, key=vkey) if both else None


def google_cloud_cli():
    return json.loads(fetch("https://dl.google.com/dl/cloudsdk/channels/rapid/"
                            "components-2.json")).get("version")


def fbreader():
    found = re.findall(r"FBReader_Book_Reader-x86_64-([\d.]+)\.AppImage",
                       fetch("https://fbreader.org/linux/packages"))
    return max(found, key=vkey) if found else None


def jlink():
    """Newest entry of the version menu of the J-Link software pack."""
    menu = re.search(r'<select[^>]*id="dl_version".*?</select>',
                     fetch("https://www.segger.com/downloads/jlink/"), re.S)
    found = re.findall(r">V(\d+\.\d+[a-z]?)</option>", menu.group(0)) if menu else []
    return max(found, key=vkey) if found else None


# Packages without a github remote-id: how to ask for the newest version.
SOURCES = {
    "app-admin/google-cloud-cli": google_cloud_cli,
    "app-misc/claude-desktop-bin": claude_desktop,
    "app-text/fbreader-bin": fbreader,
    "dev-embedded/jlink-bin": jlink,
}


def git(*args, cwd=None):
    r = subprocess.run(["git", *args], text=True, capture_output=True, cwd=cwd)
    if r.returncode:
        raise Unavailable(f"git {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout


def git_tags(slug):
    out = git("ls-remote", "--tags", "--refs", f"https://github.com/{slug}")
    return [l.split("refs/tags/", 1)[1] for l in out.splitlines()]


def newest_tag(slug, local):
    """Newest non-prerelease tag, spelled like the tag of a local version."""
    final = [t for t in git_tags(slug) if re.fullmatch(r"\D*\d+(\.\d+)*", t)]
    pvs = {re.sub(r"-r\d+$", "", v) for v in local}
    prefixes = {t[:len(t) - len(tag_to_pv(t))] for t in final if tag_to_pv(t) in pvs}
    if prefixes:
        final = [t for t in final if t[:len(t) - len(tag_to_pv(t))] in prefixes]
    if not final:
        raise Unavailable(f"{slug}: no release tags")
    return max(final, key=lambda t: vkey(tag_to_pv(t)))


_api = {}


def api_works(slug):
    """Can `gh api` read this repository?"""
    if slug not in _api:
        _api[slug] = bool(shutil.which("gh")) and subprocess.run(
            ["gh", "api", f"repos/{slug}"], capture_output=True).returncode == 0
    return _api[slug]


def gh(path, **kw):
    r = subprocess.run(["gh", "api", path], text=True, capture_output=True)
    if r.returncode:
        if kw.get("ok404") and "404" in r.stdout + r.stderr:
            return None
        sys.exit(f"gh api {path}: {r.stderr.strip() or r.stdout.strip()}")
    return json.loads(r.stdout)


def repo_root():
    return Path(subprocess.run(["git", "rev-parse", "--show-toplevel"], text=True,
                               capture_output=True, check=True).stdout.strip())


def github_slug(pkgdir: Path):
    md = pkgdir / "metadata.xml"
    if not md.is_file():
        return None
    for r in ET.parse(md).getroot().findall("./upstream/remote-id"):
        if r.get("type") == "github":
            return r.text.strip()
    return None


def vkey(v):
    """Rough Gentoo-ish version sort key (good enough to pick the newest)."""
    v = re.sub(r"-r\d+$", "", v)
    parts = re.split(r"[._-]", v)
    key = []
    for p in parts:
        m = re.match(r"^(\d+)(.*)$", p)
        if m:
            key.append((1, int(m.group(1)), m.group(2)))
        else:
            rank = {"alpha": -4, "beta": -3, "pre": -2, "rc": -1, "p": 1}.get(
                re.sub(r"\d+$", "", p), 0)
            key.append((0, rank, p))
    return key


def local_versions(pkgdir: Path):
    pn = pkgdir.name
    vs = [e.stem[len(pn) + 1:] for e in pkgdir.glob(f"{pn}-*.ebuild")]
    return sorted((v for v in vs if not re.match(r"^9999", v)), key=vkey)


def fetch_restricted(pkgdir: Path, version):
    """Does this ebuild need its distfile downloaded by hand?"""
    text = (pkgdir / f"{pkgdir.name}-{version}.ebuild").read_text()
    return any("fetch" in value.split() for _, value in
               re.findall(r"""^\s*RESTRICT\+?=(["'])(.*?)\1""", text, re.M | re.S))


def latest_release(slug):
    rel = gh(f"repos/{slug}/releases/latest", ok404=True)
    if rel:
        return rel["tag_name"], rel
    tags = gh(f"repos/{slug}/tags?per_page=30") or []
    tags = [t["name"] for t in tags if re.search(r"\d", t["name"])]
    if not tags:
        sys.exit(f"{slug}: no releases or tags")
    tag = max(tags, key=lambda t: vkey(re.sub(r"^[^\d]*", "", t)))
    return tag, None


def tag_to_pv(tag):
    return re.sub(r"^[^\d]*", "", tag)


def pv_to_tag(slug, pv, like):
    prefix = like[: len(like) - len(tag_to_pv(like))]
    if not api_works(slug):
        tags = git_tags(slug)
        for t in (prefix + pv, f"v{pv}", pv):
            if t in tags:
                return t
        sys.exit(f"{slug}: cannot find a tag for version {pv}; pass --from TAG")
    for t in dict.fromkeys([prefix + pv, f"v{pv}", pv]):
        if gh(f"repos/{slug}/git/ref/tags/{t}", ok404=True):
            return t
    sys.exit(f"{slug}: cannot find a tag for version {pv}; pass --from TAG")


def status(cpn, pkgdir, slug):
    """What is out, compared with what the overlay has."""
    local = local_versions(pkgdir)
    row = {"package": cpn, "local": local, "upstream": None, "tag": None,
           "state": "UNKNOWN", "error": None, "reason": None}
    try:
        if slug:
            row["tag"] = latest_release(slug)[0] if api_works(slug) else newest_tag(slug, local)
            row["upstream"] = tag_to_pv(row["tag"])
        elif cpn in SOURCES:
            row["upstream"] = SOURCES[cpn]()
        else:
            raise Unavailable("no github remote-id and no entry in SOURCES")
        if not row["upstream"]:
            raise Unavailable("upstream's page no longer names a version")
    except (Unavailable, ValueError) as e:
        row["error"] = str(e)
        return row
    newest = re.sub(r"-r\d+$", "", local[-1]) if local else None
    up = row["upstream"]
    row["state"] = "UP-TO-DATE" if newest == up else (
        "NEWER-UPSTREAM" if not local or vkey(up) > vkey(newest) else "LOCAL-AHEAD")
    if row["state"] == "NEWER-UPSTREAM" and local and fetch_restricted(pkgdir, local[-1]):
        row["state"] = "SKIPPED"
        row["reason"] = 'RESTRICT="fetch": the new distfile must be downloaded by hand'
    return row


def show(row):
    print(f"{row['package']:32} local {', '.join(row['local']) or '-':28} "
          f"upstream {row['upstream'] or '-':14} {row['state']}"
          + (f"  ({row['error'] or row['reason']})" if row["error"] or row["reason"] else ""))


def git_diff(slug, from_tag, to_tag, max_patch, max_notes):
    """diff() without the GitHub API."""
    with tempfile.TemporaryDirectory() as d:
        git("init", "-q", "--bare", d)
        git("fetch", "-q", "--depth", "1", f"https://github.com/{slug}",
            f"refs/tags/{from_tag}:refs/tags/old", f"refs/tags/{to_tag}:refs/tags/new", cwd=d)
        names = [l.split("\t") for l in
                 git("diff", "--no-renames", "--name-status", "old", "new", cwd=d).splitlines()]
        print(f"\n{slug}: {from_tag} -> {to_tag}: {len(names)} files changed")
        rel = [(st, f) for st, f in names if any(re.search(p, f) for p in RELEVANT)]
        print(f"\n== build-relevant files ({len(rel)})")
        for st, f in rel:
            print(f"  {st} {f}")
        logs = [f for _, f in names if re.search(CHANGELOG, f)]
        for f in [f for _, f in rel if any(re.search(p, f) for p in SHOW_PATCH)] + logs:
            lines = git("diff", "--no-renames", "old", "new", "--", f, cwd=d).splitlines()[4:]
            limit = max_notes if f in logs else max_patch
            print(f"\n== patch: {f}")
            print("\n".join(lines[:limit]))
            if len(lines) > limit:
                print(f"... ({len(lines) - limit} more lines)")
        for path, rx, label in TOOLCHAIN:
            vals = []
            for ref in ("old", "new"):
                try:
                    m = re.search(rx, git("show", f"{ref}:{path}", cwd=d), re.M)
                except Unavailable:
                    m = None
                vals.append(m.group(1) if m else "-")
            if vals != ["-", "-"]:
                print(f"\n== {label}: {vals[0]} -> {vals[1]}")
    print(f"\n== release notes: not readable here; see https://github.com/{slug}/releases")


# Toolchain minimums: file, pattern, label.
TOOLCHAIN = (("go.mod", r"^go (\S+)", "go directive"),
             ("Cargo.toml", r'^rust-version\s*=\s*"([^"]+)"', "rust-version"))


def diff(slug, from_tag, to_tag, max_patch, max_notes):
    if not api_works(slug):
        return git_diff(slug, from_tag, to_tag, max_patch, max_notes)
    cmp = gh(f"repos/{slug}/compare/{from_tag}...{to_tag}")
    files = cmp.get("files", [])
    print(f"\n{slug}: {from_tag} -> {to_tag}: {cmp.get('total_commits')} commits, "
          f"{len(files)} files changed" + (" (GitHub caps the list at 300)" if len(files) >= 300 else ""))
    rel = [f for f in files if any(re.search(p, f["filename"]) for p in RELEVANT)]
    print(f"\n== build-relevant files ({len(rel)})")
    for f in rel:
        print(f"  {f['status']:9} +{f['additions']:<5} -{f['deletions']:<5} {f['filename']}")
    for f in rel:
        if any(re.search(p, f["filename"]) for p in SHOW_PATCH) and f.get("patch"):
            lines = f["patch"].splitlines()
            print(f"\n== patch: {f['filename']}")
            print("\n".join(lines[:max_patch]))
            if len(lines) > max_patch:
                print(f"... ({len(lines) - max_patch} more lines)")
    # Toolchain minimum, read from the new tag's file directly (diff may miss it).
    for path, rx, label in TOOLCHAIN:
        old = file_at(slug, path, from_tag)
        new = file_at(slug, path, to_tag)
        if new is None:
            continue
        o = re.search(rx, old or "", re.M)
        n = re.search(rx, new, re.M)
        print(f"\n== {label}: {o.group(1) if o else '-'} -> {n.group(1) if n else '-'}")
    # Release notes of every release in (from, to], oldest first: options,
    # dependencies and breaking changes often land in an intermediate release.
    lo, hi = vkey(tag_to_pv(from_tag)), vkey(tag_to_pv(to_tag))
    rels = [r for r in (gh(f"repos/{slug}/releases?per_page=100") or [])
            if not r.get("draft") and lo < vkey(tag_to_pv(r["tag_name"])) <= hi]
    for r in sorted(rels, key=lambda r: vkey(tag_to_pv(r["tag_name"]))):
        body = (r.get("body") or "").strip().splitlines()
        print(f"\n== release notes {r['tag_name']}" + (" (prerelease)" if r.get("prerelease") else "")
              + (f" (first {max_notes} of {len(body)} lines)" if len(body) > max_notes else ""))
        print("\n".join(body[:max_notes]) or "(empty)")


def file_at(slug, path, ref):
    r = gh(f"repos/{slug}/contents/{path}?ref={ref}", ok404=True)
    if not r or "content" not in r:
        return None
    return base64.b64decode(r["content"]).decode(errors="replace")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("cpn", nargs="?", help="category/package")
    ap.add_argument("--all", action="store_true", help="status of every package")
    ap.add_argument("--json", action="store_true", help="with --all: print JSON")
    ap.add_argument("--diff", action="store_true")
    ap.add_argument("--from", dest="from_tag", help="old upstream tag (default: newest local)")
    ap.add_argument("--to", dest="to_tag", help="new upstream tag (default: latest release)")
    ap.add_argument("--max-patch", type=int, default=80)
    ap.add_argument("--max-notes", type=int, default=60, help="lines of each release's notes")
    a = ap.parse_args()
    root = repo_root()

    if a.all:
        rows = []
        for eb in sorted({e.parent for e in root.glob("*/*/*.ebuild")}):
            rows.append(status(f"{eb.parent.name}/{eb.name}", eb, github_slug(eb)))
            if not a.json:
                show(rows[-1])
        if a.json:
            print(json.dumps(rows, indent=1))
        return
    if not a.cpn:
        ap.error("give CAT/PN or --all")
    pkgdir = root / a.cpn
    slug = github_slug(pkgdir)
    row = status(a.cpn, pkgdir, slug)
    show(row)
    latest_tag, local = row["tag"], row["local"]
    if a.diff and not slug:
        sys.exit(f"{a.cpn}: no <remote-id type=\"github\"> in metadata.xml, nothing to diff")
    if a.diff and not (a.to_tag or latest_tag):
        sys.exit("upstream's newest tag is unknown; pass --to TAG")
    if a.diff:
        to_tag = a.to_tag or latest_tag
        if a.from_tag:
            from_tag = a.from_tag
        elif local:
            from_tag = pv_to_tag(slug, re.sub(r"-r\d+$", "", local[-1]), to_tag)
        else:
            sys.exit("no local version to diff from; pass --from")
        diff(slug, from_tag, to_tag, a.max_patch, a.max_notes)


if __name__ == "__main__":
    main()
