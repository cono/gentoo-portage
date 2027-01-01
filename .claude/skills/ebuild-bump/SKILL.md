---
name: ebuild-bump
description: Use when updating a package already in this Gentoo overlay to a new upstream version - "bump X", "update X to 1.2", "is there a new X", "check for updates", "which packages are outdated" - or when making a revision bump (-rN) of an existing ebuild. For app-misc/claude-desktop-bin use the bump-claude-desktop skill instead.
---

# Bumping an ebuild in this overlay

A bump is not "rename the file". The question is: **does the old ebuild still
describe the new release?** Dependencies, build options, features, toolchain
minimums and installed files all drift between releases, and the old ebuild
keeps "working" on paper until a user's emerge fails.

## Workflow

1. **What's out**:
   `python3 -B .claude/skills/ebuild-bump/scripts/upstream.py CAT/PN`
   (`--all` for every package; packages without a github remote-id need a
   manual look at their homepage).
   `SKIPPED` means a newer version exists but the ebuild has
   `RESTRICT="fetch"`: ask the user to accept upstream's terms and download the
   file (`pkg_nofetch` in the ebuild says from where), check that it is not an
   HTML page, copy it into `DISTDIR` under the name in `SRC_URI`, then go on.
   Never accept the terms for them. With no `--diff` for such packages, compare
   the old and new archive instead (file list, `NEEDED` sonames).
2. **What changed upstream** between the newest local version and the target:
   `python3 -B .claude/skills/ebuild-bump/scripts/upstream.py CAT/PN --diff`
   (`--to TAG` for a specific release). It lists build-relevant files that
   changed, shows patches of go.mod / Cargo.toml / meson.build /
   CMakeLists.txt / options / LICENSE, the go / rust-version minimums, and the
   release notes of every release in between (skipped intermediate releases
   are where new options and breaking changes hide). Read it all and map each change onto the ebuild:

   | Upstream change | Ebuild change |
   |---|---|
   | `go` directive | `BDEPEND=">=dev-lang/go-X"` (exact string) |
   | new crates (any Rust bump) | `RUST_MIN_VER` from `crates_min_rust.py` after step 4; upstream's own `rust-version` is often absent |
   | new/removed `dependency()`, `find_package`, `-sys` crate | DEPEND/RDEPEND |
   | new/removed meson option or cargo feature | IUSE, `meson_use`, `myfeatures`, metadata.xml `<use>` |
   | LICENSE file changed | `LICENSE` |
   | new man pages, completions, .desktop, services | `src_install` |
   | release notes: "removed", "breaking", "renamed" | check `src_install` paths still exist |

3. **Create the new ebuild** as a copy of the newest one: `cp
   CAT/PN/PN-OLD.ebuild CAT/PN/PN-NEW.ebuild`, then apply step 2's changes.
   Set the header to the current year. Check metadata.xml while there: the
   maintainer must be `q@cono.org.ua` (packages copied from ::gentoo carry
   someone else's address).
   metadata.xml is shared by every version in the directory: a USE flag the
   new version drops keeps its `<use>` entry while an older ebuild still
   uses it. Tell the user about removed flags (their package.use may set them).
   Keep `KEYWORDS` as they were: in this overlay some packages are keyworded
   stable on purpose (tagged releases need no accept_keywords entry). If a new
   dependency is only `~arch` in ::gentoo, put it under a USE flag and tell the
   user rather than silently dropping the stable keyword.
   Leave the older ebuilds alone here; step 7 removes those past the limit.
4. **Regenerate dependencies** that are pinned per version:
   - Rust (`CRATES=`): pycargoebuild in-place mode (`-C -i PN-NEW.ebuild`) on
     the new release's unpacked source; the exact command (it needs `-M -d -l`
     under uvx) is in ecosystems.md.
   - Go with a vendor tarball: `python3 -B
     .claude/skills/ebuild-new/scripts/go_vendor.py CAT/PN/PN-NEW.ebuild`.
   - Go still on `EGO_SUM`: convert it now - delete the `EGO_SUM` array and
     `go-module_set_globals`, add the vendor tarball line from go_vendor.py.
   - Details: `.claude/skills/ebuild-new/ecosystems.md`.
5. `ebuild CAT/PN/PN-NEW.ebuild manifest` (thick Manifest; never hand-edit).
6. **Test** (ebuild-test skill):
   `python3 -B .claude/skills/ebuild-test/scripts/test_ebuild.py CAT/PN/PN-NEW.ebuild --smoke 'PN --version'`
   plus `--use` runs for flags you touched. The report diffs the merged file
   list against the version installed on this machine: explain every file
   that disappeared.
7. **Prune**, only on PASS (or WARN with every item explained):
   `python3 -B .claude/skills/ebuild-bump/scripts/prune_old.py CAT/PN`
   The overlay keeps the **four newest** versions of every package. Live ebuilds
   (`9999`, no keywords) are a breed of their own: not counted, never deleted.
   The script also spares versions that are installed, that another ebuild here
   depends on, or that are in its `ALWAYS_KEEP`. Don't delete by hand. If it
   deleted something, also remove `files/` entries and metadata.xml `<use>` flags
   that no remaining ebuild uses, then run `ebuild ... manifest` again.
8. **Publish**, under the same condition:
   - Go vendor tarball: `go_vendor.py ... --upload` **before** pushing.
   - `git add CAT/PN`; commit `CAT/PN: add NEW` with a body that says what
     changed in the ebuild and why (or "straight copy; upstream diff touched
     no build files") and which old versions were removed, plus the `Co-Authored-By:` trailer.
   - `git push` to `master`; remind the user: `sudo emaint sync -r cono && emerge -av PN`.

## Revision bumps (-rN)

Same version, changed ebuild: bump `-rN` when installed users must rebuild
(runtime fix, new installed files, dependency or `:=` slot-operator change,
license change). Build-only fixes, comments, and SRC_URI/deps-tarball changes
with identical installed results are edited in place, no revision.

## Red flags - stop and look again

- The new ebuild is byte-identical to the old one but the upstream diff
  showed build-file changes.
- You removed a USE flag, a cargo feature, or a dependency without the
  upstream diff showing it went away.
- "Builds fine" based on `ebuild ... compile` only: install-time QA and
  `src_install` paths are where bumps break. Run the test script.
- About to use `sudo`, `qmerge`, `emerge`, or write to `/var/db/repos/cono`.
