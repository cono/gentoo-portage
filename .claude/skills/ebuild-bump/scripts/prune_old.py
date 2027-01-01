#!/usr/bin/env python3
"""Keep only the newest versions of a package of this overlay.

  prune_old.py CAT/PN [--keep N] [--dry-run]

Deletes every ebuild past the N newest (default 4) and regenerates the
Manifest. Nothing is staged or committed. Needs Portage; elsewhere run it
through gentoo-box.sh run.

Live ebuilds (9999, or no KEYWORDS) are outside the rule: not counted, never
deleted. These stay on top of the N newest:
  - versions in ALWAYS_KEEP
  - versions installed on this machine
  - the newest version matching a dependency of another ebuild in the overlay
    that none of the kept versions satisfies
"""

import argparse
import re
import subprocess
import sys
from functools import cmp_to_key
from pathlib import Path

import portage
from portage.dep import match_from_list
from portage.exception import InvalidAtom
from portage.versions import vercmp

REPO = Path(__file__).resolve().parents[4]
ALWAYS_KEEP = {
    "dev-libs/openvpn3-core": {"3.11.1"},   # see CLAUDE.md, Future Development
}


def is_live(version, ebuild):
    return "9999" in version or not re.search(
        r"""^\s*KEYWORDS=["']?[^"'\s]""", ebuild.read_text(), re.M)


def dependencies_on(cpn):
    """(ebuild, atom) for each versioned dependency on cpn in other packages."""
    for eb in sorted(REPO.glob("*/*/*.ebuild")):
        if eb.parent == REPO / cpn:
            continue
        pv = re.sub(r"-r\d+$", "", eb.stem[len(eb.parent.name) + 1:])
        text = re.sub(r"(^|\s)#.*", "", eb.read_text()).replace("${PV}", pv)
        for atom in re.findall(r"(?:[<>]=?|=|~)" + re.escape(cpn) + r"-[^\s:\[\"')]+", text):
            yield eb, atom


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("package", metavar="CAT/PN")
    ap.add_argument("--keep", type=int, default=4)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    if args.keep < 1:
        ap.error("--keep must be at least 1")
    cpn = args.package.strip("/")
    pkgdir = REPO / cpn
    pn = pkgdir.name

    ebuilds = {e.stem[len(pn) + 1:]: e for e in pkgdir.glob(f"{pn}-*.ebuild")}
    if not ebuilds:
        sys.exit(f"no ebuilds in {pkgdir}")
    live = {v for v, e in ebuilds.items() if is_live(v, e)}
    versions = sorted(ebuilds.keys() - live, key=cmp_to_key(vercmp), reverse=True)
    kept, old = versions[:args.keep], versions[args.keep:]

    extra = {v: "always kept" for v in old if v in ALWAYS_KEEP.get(cpn, ())}
    installed = portage.db[portage.root]["vartree"].dbapi.match(cpn)
    for v in old:
        if f"{cpn}-{v}" in installed:
            extra.setdefault(v, "installed here")
    if old:
        for eb, atom in dependencies_on(cpn):
            try:
                hits = [c[len(cpn) + 1:] for c in
                        match_from_list(atom, [f"{cpn}-{v}" for v in versions])]
            except InvalidAtom:
                sys.exit(f"cannot read the dependency {atom} in {eb.relative_to(REPO)}; "
                         "nothing deleted, prune by hand")
            if hits and not any(h in kept or h in extra for h in hits):
                extra[max(hits, key=cmp_to_key(vercmp))] = f"needed by {eb.stem}"
    drop = [v for v in old if v not in extra]

    print(f"kept: {' '.join(kept) or 'none'}")
    for v, why in extra.items():
        print(f"kept as well: {v} ({why})")
    if live:
        print(f"live, not counted: {' '.join(sorted(live))}")
    if args.dry_run or not drop:
        print(f"would delete: {' '.join(drop)}" if drop else "nothing to delete")
        return

    saved = {ebuilds[v]: ebuilds[v].read_bytes() for v in drop}
    for path in saved:
        path.unlink()
    # Drops the DIST and EBUILD lines of the deleted versions.
    r = subprocess.run(["ebuild", ebuilds[kept[0]].name, "manifest"], cwd=pkgdir,
                       text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if r.returncode:
        for path, data in saved.items():
            path.write_bytes(data)
        sys.exit(f"{r.stdout}\nebuild manifest failed; the old ebuilds are back")
    print(f"deleted: {' '.join(drop)}")


if __name__ == "__main__":
    main()
