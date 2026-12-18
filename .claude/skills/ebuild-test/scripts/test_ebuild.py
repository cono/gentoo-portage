#!/usr/bin/env python3
"""Test one ebuild of this overlay end to end, as an ordinary user.

Runs, in order:
  1. overlay policy checks  (metadata.xml maintainer, thick Manifest)
  2. `ebuild ... manifest`  (refreshes stale digests, reports whether it did)
  3. distfile sanity        (HTML error pages saved as distfiles)
  4. pkgcheck scan          (via `pkgcheck` or `uvx pkgcheck`)
  5. `ebuild ... clean test install merge` into a throwaway ROOT
  6. QA notices, merged file list, diff against the installed version
  7. optional smoke commands run against the merged ROOT

Why it works without root: Portage switches to "unprivileged mode" by itself
when ROOT is a directory the current user can write. It then installs files
owned by that user instead of chown'ing them to root, so the whole
src_install + merge + pkg_postinst path runs, and with it every install-time
QA check (go.mod vs BDEPEND, soname deps, bad paths, ...).

Output is a compact report ending in one line:  VERDICT: PASS | WARN | FAIL
Exit status is 1 on FAIL, else 0. The full build log stays on disk.
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

MAINTAINER_EMAIL = "q@cono.org.ua"

# pkgcheck results that are policy for ::gentoo but meaningless in a personal
# overlay, where everything is ~arch and old versions are kept on purpose.
PKGCHECK_IGNORE = {
    "UnstableOnly",
    "RedundantVersion",
    "PotentialStable",
    "StableRequest",
    "LaggingStable",
}

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


class Report:
    def __init__(self):
        self.fails, self.warns, self.notes = [], [], []
        self.sections = []

    def fail(self, msg):
        self.fails.append(msg)

    def warn(self, msg):
        self.warns.append(msg)

    def note(self, msg):
        self.notes.append(msg)

    def section(self, title, body):
        body = body.rstrip()
        if body:
            self.sections.append((title, body))

    def finish(self):
        for title, body in self.sections:
            print(f"\n== {title}\n{body}")
        for title, items in (("notes", self.notes), ("warnings", self.warns),
                             ("failures", self.fails)):
            if items:
                print(f"\n== {title}")
                for i in items:
                    print(f"  - {i}")
        verdict = "FAIL" if self.fails else "WARN" if self.warns else "PASS"
        print(f"\nVERDICT: {verdict}")
        return 1 if self.fails else 0


def run(cmd, **kw):
    kw.setdefault("text", True)
    kw.setdefault("stdout", subprocess.PIPE)
    kw.setdefault("stderr", subprocess.STDOUT)
    return subprocess.run(cmd, **kw)


def find_repo_root(start: Path) -> Path:
    for d in [start, *start.parents]:
        if (d / "metadata" / "layout.conf").is_file():
            return d
    sys.exit(f"{start}: not inside an ebuild repository (no metadata/layout.conf)")


def ebuild_var(text, name):
    """Value of a simple top-level NAME="..." assignment (multi-line ok)."""
    m = re.search(rf'^{name}="(.*?)"', text, re.M | re.S)
    return m.group(1) if m else None


# --------------------------------------------------------------- policy ---

def check_metadata(pkgdir: Path, rep: Report):
    md = pkgdir / "metadata.xml"
    if not md.is_file():
        rep.fail("metadata.xml is missing")
        return
    try:
        root = ET.parse(md).getroot()
    except ET.ParseError as e:
        rep.fail(f"metadata.xml does not parse: {e}")
        return
    emails = [e.text.strip() for e in root.findall("./maintainer/email") if e.text]
    if not emails:
        rep.fail(f"metadata.xml has no <maintainer><email>; use {MAINTAINER_EMAIL}")
    for e in emails:
        if e != MAINTAINER_EMAIL:
            rep.fail(f"metadata.xml maintainer email is {e!r}; this public overlay "
                     f"must use {MAINTAINER_EMAIL}")
    if root.find("./upstream/remote-id") is None:
        rep.note("metadata.xml has no <upstream><remote-id>; fine when upstream is not on "
                 "GitHub, otherwise add it (ebuild-bump's upstream.py reads it)")


def check_manifest(pkgdir: Path, rep: Report):
    """Thick manifest: EBUILD line per ebuild, MISC metadata.xml, AUX per file."""
    mf = pkgdir / "Manifest"
    if not mf.is_file():
        rep.fail("Manifest is missing")
        return
    entries = set()
    for line in mf.read_text().splitlines():
        parts = line.split()
        if len(parts) >= 2:
            entries.add((parts[0], parts[1]))
    for eb in sorted(pkgdir.glob("*.ebuild")):
        if ("EBUILD", eb.name) not in entries:
            rep.fail(f"Manifest lacks an EBUILD line for {eb.name}")
    if ("MISC", "metadata.xml") not in entries:
        rep.fail("Manifest lacks the MISC metadata.xml line (overlay uses thick manifests)")
    files = pkgdir / "files"
    if files.is_dir():
        for f in sorted(p for p in files.rglob("*") if p.is_file()):
            rel = str(f.relative_to(files))
            if ("AUX", rel) not in entries:
                rep.fail(f"Manifest lacks an AUX line for files/{rel}")


def regen_manifest(ebuild: Path, rep: Report):
    mf = ebuild.parent / "Manifest"
    before = mf.read_bytes() if mf.exists() else b""
    r = run(["ebuild", str(ebuild), "manifest"], cwd=ebuild.parent)
    if r.returncode:
        rep.fail("`ebuild manifest` failed:\n" + indent(tail(r.stdout, 25)))
        return False
    after = mf.read_bytes()
    if before != after:
        rep.note("Manifest was stale and has been regenerated: stage it with the ebuild")
    return True


def check_distfiles(pkgdir: Path, rep: Report):
    """Catch mirrors that answered with an HTML page saved under the distfile
    name (seen with goproxy.io for EGO_SUM .mod/.zip files). `ebuild manifest`
    happily digests such a page, and later re-runs do NOT re-digest it."""
    distdir = Path(run(["portageq", "distdir"]).stdout.strip() or "/var/cache/distfiles")
    for line in (pkgdir / "Manifest").read_text().splitlines():
        parts = line.split()
        if len(parts) < 3 or parts[0] != "DIST":
            continue
        f = distdir / parts[1]
        if not f.is_file():
            continue
        head = f.open("rb").read(512).lstrip().lower()
        if head.startswith((b"<!doctype html", b"<html")):
            rep.fail(f"distfile {parts[1]} is an HTML page, not the real file. Delete "
                     f"it from {distdir}, fetch the real file, then run "
                     f"`ebuild --force <pkg>.ebuild manifest` (plain `manifest` keeps "
                     f"the bad digest)")


def run_pkgcheck(repo: Path, cpn: str, rep: Report):
    if not (repo / "profiles" / "repo_name").is_file():
        rep.fail("profiles/repo_name is missing: without it pkgcheck does not see this "
                 "overlay and silently scans ::gentoo's package of the same name. "
                 "Restore the file (one line: the repo name)")
        return
    if shutil.which("pkgcheck"):
        cmd = ["pkgcheck"]
    elif shutil.which("uvx"):
        cmd = ["uvx", "--quiet", "pkgcheck"]
    else:
        rep.warn("pkgcheck unavailable (neither pkgcheck nor uvx found); lint skipped")
        return
    r = run(cmd + ["scan", "--color", "n", cpn], cwd=repo)
    kept = []
    for line in r.stdout.splitlines():
        s = line.strip()
        if not s or s == cpn or s.startswith(("Downloading", "Downloaded", "Installed")):
            continue
        if s.split(":", 1)[0] in PKGCHECK_IGNORE:
            continue
        kept.append(s)
    if not kept:
        rep.note("pkgcheck: clean")
    else:
        rep.section("pkgcheck", "\n".join(kept))
        rep.warn(f"pkgcheck reported {len(kept)} result(s), see the pkgcheck section; "
                 f"fix them or explain why they don't apply")


# ---------------------------------------------------------------- build ---

def _depcheck_child(repo: str, cpv: str):
    """Print DEPEND+BDEPEND atoms (for the effective USE) not installed here."""
    os.environ["PORTDIR_OVERLAY"] = repo + " " + os.environ.get("PORTDIR_OVERLAY", "")
    import portage
    from portage.dep import Atom, use_reduce
    portdb = portage.db[portage.root]["porttree"].dbapi
    vardb = portage.db[portage.root]["vartree"].dbapi
    name = portdb.repositories.get_name_for_location(repo)
    dep, bdep = portdb.aux_get(cpv, ["DEPEND", "BDEPEND"], myrepo=name)
    settings = portage.config(clone=portage.settings)
    settings.setcpv(cpv, mydb=portdb)
    use = set(settings["PORTAGE_USE"].split())

    def ok(node):
        if isinstance(node, list):
            if node and node[0] == "||":
                return any(ok(n) for n in node[1:])
            return all(ok(n) for n in node)
        if not isinstance(node, Atom) or node.blocker:
            return True
        return bool(vardb.match(node))

    missing = []
    for node in use_reduce(f"{dep} {bdep}", uselist=use, token_class=Atom, opconvert=True):
        if not ok(node):
            missing.append(str(node) if not isinstance(node, list) else
                           "|| ( " + " ".join(map(str, node[1:])) + " )")
    print("\n".join(dict.fromkeys(missing)))


def check_build_deps(repo: Path, cpv: str, env: dict, rep: Report) -> bool:
    # The host's installed packages, not the empty scratch ROOT.
    env = {k: v for k, v in env.items() if k not in ("ROOT", "EROOT", "PORTAGE_TMPDIR")}
    r = subprocess.run([sys.executable, "-B", __file__, "--_depcheck", str(repo), cpv],
                       env=env, text=True, capture_output=True)
    if r.returncode:
        rep.warn("could not pre-check build dependencies:\n" + indent(tail(r.stderr, 8)))
        return True
    missing = [l for l in r.stdout.splitlines() if l.strip()]
    if missing:
        rep.fail("build dependencies not installed on this host (for this USE): "
                 + ", ".join(missing) + ". Building here cannot work: test on a machine "
                 "that has them (see 'Testing on another machine' in the skill), or "
                 "ask the user to install them")
        return False
    return True


def qa_blocks(log: str):
    """Group ' * QA Notice: ...' lines with their indented continuation lines."""
    blocks, cur = [], None
    for line in log.splitlines():
        if "QA Notice" in line:
            cur = [line.strip()]
            blocks.append(cur)
        elif cur is not None and line.startswith(" * ") and "QA Notice" not in line:
            if line.strip() not in ("*",):
                cur.append(line.strip())
        else:
            cur = None
    return blocks


def host_has_soname(soname: str) -> bool:
    r = run(["/sbin/ldconfig", "-p"]) if Path("/sbin/ldconfig").exists() else run(["ldconfig", "-p"])
    return any(l.strip().startswith(soname + " ") for l in r.stdout.splitlines())


def filter_qa(blocks, rep: Report):
    """Drop findings caused only by the scratch ROOT being empty."""
    kept = []
    for b in blocks:
        if "Unresolved soname dependencies" in b[0]:
            missing = []
            for l in b[1:]:
                m = re.match(r"\*\s+(\S+):\s+(.*)", l)
                if m:
                    for so in m.group(2).split():
                        if not host_has_soname(so):
                            missing.append(f"{m.group(1)}: {so}")
            if missing:
                kept.append([b[0] + " (not provided on the host either)", *missing])
            else:
                rep.note("soname QA notice ignored: every listed soname exists on the "
                         "host; the scratch ROOT simply has no packages installed")
            continue
        kept.append(b)
    return kept


def contents(root: Path, cpf: str):
    f = root / "var" / "db" / "pkg" / cpf / "CONTENTS"
    out = []
    if f.is_file():
        for line in f.read_text().splitlines():
            kind, rest = line.split(" ", 1)
            if kind == "obj":
                out.append(rest.rsplit(" ", 2)[0])
            elif kind == "sym":
                out.append(rest.split(" -> ")[0] + " -> " + rest.split(" -> ")[1].rsplit(" ", 1)[0])
    return out


def installed_files(cpn: str):
    """(PVR, files) of the version installed on the host, read via portage-utils."""
    if not shutil.which("qlist"):
        return None, None
    r = run(["qlist", "-ICev", cpn])
    if r.returncode or not r.stdout.strip():
        return None, None
    pvr = r.stdout.split()[0][len(cpn) + 1:]
    r = run(["qlist", "-Ce", cpn])
    return pvr, [l.strip() for l in r.stdout.splitlines() if l.strip()]


def normalise(paths, pvr):
    """Replace the version in paths (doc dirs etc.) so versions compare."""
    pv = re.sub(r"-r\d+$", "", pvr)
    return {p.split(" -> ")[0].replace(pvr, "<V>").replace(pv, "<V>") for p in paths}


def build(ebuild: Path, args, rep: Report, cpn: str, pf: str, pvr: str):
    work = Path(tempfile.mkdtemp(prefix=f"ebuild-test.{pf}.", dir=args.tmpdir))
    root, ptmp = work / "root", work / "tmp"
    root.mkdir()
    ptmp.mkdir()
    log = work / "build.log"

    env = dict(os.environ)
    env.update(PORTAGE_TMPDIR=str(ptmp), ROOT=str(root), NOCOLOR="true")
    feats = env.get("FEATURES", "")
    env["FEATURES"] = (feats + (" -test" if args.no_test else " test")).strip()
    if args.use is not None:
        env["USE"] = args.use

    if args.keep:
        env["FEATURES"] += " keepwork"
    if args.no_depcheck:
        rep.note("dependency pre-check skipped (--no-depcheck)")
    elif not check_build_deps(find_repo_root(ebuild.parent), cpn.split("/")[0] + "/" + pf, env, rep):
        rm_tree(work)  # nothing was built; keep no empty dir around
        rep.notes = [n for n in rep.notes if not n.startswith("build dir:")]
        return work, False

    phases = ["clean", "test", "install", "merge"]
    if args.no_test:
        phases.remove("test")
    rep.note(f"build dir: {work}  (log: {log})")
    with log.open("w") as fh:
        r = subprocess.run(["ebuild", str(ebuild), *phases], cwd=ebuild.parent,
                           env=env, stdout=fh, stderr=subprocess.STDOUT, text=True)
    text = ANSI.sub("", log.read_text(errors="replace"))

    tests = [l for l in text.splitlines()
             if re.match(r"^(ok |FAIL|--- FAIL|PASS|test result:|Ran \d+ tests|=+ .*(passed|failed)"
                         r"|(Ok|Fail|Expected Fail|Unexpected Pass|Skipped|Timeout):\s+\d+"
                         r"|\s*\d+/\d+ \S+\s+(FAIL|TIMEOUT)\b)", l)]
    if tests:
        rep.section("test output (summary lines)", "\n".join(tests[:30]))
    if ">>> Test phase" not in text and not args.no_test:
        rep.note("no test phase ran (RESTRICT=test, or the package has no src_test)")

    blocks = filter_qa(qa_blocks(text), rep)
    if blocks:
        rep.section("QA notices", "\n\n".join("\n".join(b) for b in blocks))
        rep.warn(f"{len(blocks)} QA notice(s): fix them (they are what users will see on "
                 f"emerge) or say explicitly why one is acceptable")

    cpf = f"{cpn.split('/')[0]}/{pf}"
    if r.returncode != 0 or f"{cpf} merged." not in text:
        errs = [l for l in text.splitlines() if re.search(r"(ERROR:|!!!|die\b|error:)", l)
                and "/etc/gitconfig" not in l]
        rep.section("build failure (log tail)", tail(text, 40))
        if errs:
            rep.section("error lines", "\n".join(errs[-15:]))
        rep.fail(f"`ebuild {' '.join(phases)}` exited {r.returncode}; build dir kept at {work}")
        return work, False

    files = contents(root, cpf)
    if not files:
        rep.warn("merge produced no files")
    shown = files if len(files) <= args.max_files else files[:args.max_files] + [
        f"... ({len(files) - args.max_files} more)"]
    rep.section(f"merged files ({len(files)})", "\n".join(shown))

    old_pvr, old_files = installed_files(cpn)
    if old_files is not None:
        a, b = normalise(old_files, old_pvr), normalise(files, pvr)
        gone, new = sorted(a - b), sorted(b - a)
        body = "\n".join([f"- {p}" for p in gone[:40]] + [f"+ {p}" for p in new[:40]])
        rep.section(f"file list vs installed {cpn}-{old_pvr}",
                    body or "identical (version strings normalised)")
        if gone:
            rep.warn(f"{len(gone)} file(s) installed by {old_pvr} are gone in this "
                     f"version: confirm that is intended")

    for cmd in args.smoke:
        senv = dict(os.environ)
        senv["PATH"] = f"{root}/usr/bin:{root}/bin:{root}/usr/sbin:" + senv["PATH"]
        senv["LD_LIBRARY_PATH"] = f"{root}/usr/lib64:{root}/usr/lib"
        s = subprocess.run(["bash", "-c", cmd], env=senv, text=True, timeout=120,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        rep.section(f"smoke: {cmd}  (exit {s.returncode})", tail(s.stdout, 15))
        if s.returncode:
            rep.fail(f"smoke command failed: {cmd}")
    return work, True


def tail(s, n):
    return "\n".join(s.rstrip().splitlines()[-n:])


def indent(s):
    return "\n".join("    " + l for l in s.splitlines())


def rm_tree(p: Path):
    # Go module caches are extracted read-only; make them deletable first.
    subprocess.run(["chmod", "-R", "u+w", str(p)], stderr=subprocess.DEVNULL)
    shutil.rmtree(p, ignore_errors=True)


def main():
    if len(sys.argv) == 4 and sys.argv[1] == "--_depcheck":
        _depcheck_child(sys.argv[2], sys.argv[3])
        return
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("ebuild", type=Path)
    ap.add_argument("--no-test", action="store_true", help="skip src_test (FEATURES=-test)")
    ap.add_argument("--use", help='USE flags for this build, e.g. "pdf -sixel"')
    ap.add_argument("--smoke", action="append", default=[], metavar="CMD",
                    help="shell command to run with the merged ROOT on PATH; repeatable")
    ap.add_argument("--no-build", action="store_true", help="checks and pkgcheck only")
    ap.add_argument("--no-pkgcheck", action="store_true")
    ap.add_argument("--no-depcheck", action="store_true",
                    help="skip the installed-dependency pre-check (only when the build gets "
                         "a dependency another way, e.g. MYMESONARGS pointing at a kept ROOT)")
    ap.add_argument("--keep", action="store_true",
                    help="keep the build dir, incl. work/ (FEATURES=keepwork)")
    ap.add_argument("--tmpdir", default=os.environ.get("TMPDIR", "/tmp"),
                    help="parent dir for the throwaway PORTAGE_TMPDIR and ROOT")
    ap.add_argument("--max-files", type=int, default=60)
    args = ap.parse_args()

    if os.geteuid() == 0:
        sys.exit("run this as your normal user, not root")
    ebuild = args.ebuild.resolve()
    if not ebuild.is_file() or ebuild.suffix != ".ebuild":
        sys.exit(f"{args.ebuild}: not an ebuild file")
    pkgdir = ebuild.parent
    repo = find_repo_root(pkgdir)
    if repo.is_relative_to(Path("/var/db")):
        sys.exit("refusing to work under /var/db: test the ebuild in the git checkout")
    cpn = f"{pkgdir.parent.name}/{pkgdir.name}"
    pf = ebuild.stem
    pvr = pf[len(pkgdir.name) + 1:]

    rep = Report()
    print(f"testing {cpn}  ({ebuild.name})  in {repo}")
    check_metadata(pkgdir, rep)
    if regen_manifest(ebuild, rep):
        check_manifest(pkgdir, rep)
        check_distfiles(pkgdir, rep)
    if not args.no_pkgcheck:
        run_pkgcheck(repo, cpn, rep)

    if not args.no_build and not rep.fails:
        work, ok = build(ebuild, args, rep, cpn, pf, pvr)
        if ok and not args.keep:
            rm_tree(work)
            rep.notes = [n for n in rep.notes if not n.startswith("build dir:")]
    elif rep.fails:
        rep.note("build skipped because earlier checks failed")
    sys.exit(rep.finish())


if __name__ == "__main__":
    main()
