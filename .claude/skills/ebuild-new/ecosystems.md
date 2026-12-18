# Per-ecosystem notes

Scripts live in `.claude/skills/ebuild-new/scripts/`; run everything from the
overlay root. Fetch upstream sources into a `mktemp -d` dir, never the repo.

## Go (`inherit go-module`)

| Upstream ships | Do |
|---|---|
| `vendor/` directory | nothing extra: SRC_URI is just the source tarball |
| no `vendor/` | vendor tarball via `go_vendor.py` (below) |

**Never write EGO_SUM.** It is deprecated: every build prints a QA notice that
says it will become fatal, the Manifest grows a line per module, and the
goproxy mirror can save HTML error pages as distfiles. Existing EGO_SUM
ebuilds get converted on their next bump.

```bash
python3 -B .claude/skills/ebuild-new/scripts/go_vendor.py CAT/PN/PN-VER.ebuild
```

It writes only to a temp dir and DISTDIR (`/var/cache/distfiles`, shared with
system emerges; harmless, it's just one more distfile). It downloads the
upstream tag, runs `go mod vendor` (verified against
upstream's go.sum; nothing is compiled), packs `${P}/vendor` reproducibly into
`${P}-vendor.tar.xz`, drops it in DISTDIR so `ebuild manifest` and the test
build use it locally, and prints:
- the SRC_URI line to add (the overlay's `distfiles` release),
- `BDEPEND` from the go.mod `go` directive,
- a license audit of the vendored modules → `LICENSE+=` line, plus any module
  it could not classify (open those by hand).

Then `ebuild ... manifest` and test. Publish with `--upload` only right before
pushing (see SKILL.md). It refuses to replace an already published asset: the
Manifest pins its hash. If a published tarball must change, give it a new name.

```bash
SRC_URI="
	https://github.com/OWNER/REPO/archive/v${PV}.tar.gz -> ${P}.tar.gz
	https://github.com/cono/gentoo-portage/releases/download/distfiles/${P}-vendor.tar.xz
"
```

Build: take upstream's version-stamping ldflags from `.goreleaser.yml` or the
Makefile (`-X main.version=v${PV}`), but **drop `-s -w`**: Portage strips and
splits debug info itself, and pre-stripped binaries trigger a QA notice.
`ego` wraps `go` with Gentoo's flags.

Tests: go-module defines no `src_test`, so the default would run upstream's
`make test`/`make check` (often `go get`, `-race`, network). Always write
`src_test() { ego test ./...; }`; skip a broken upstream test with
`-skip '^TestName$'` and a comment saying why.

## Rust (`inherit cargo`)

pycargoebuild generates `CRATES` and the crate `LICENSE+=` line. It is not
installed system-wide; run it through `uvx`, which has no `portage` module, so
always pass DISTDIR and the license mapping explicitly (`-d`, `-l`), and `-M`
(it would otherwise call `pkgdev`, which is not installed). Then run
`ebuild ... manifest`.

```bash
SRC=$(mktemp -d); curl -fsSL https://github.com/OWNER/REPO/archive/refs/tags/vVER.tar.gz | tar -xz -C "$SRC"
PCE=(uvx pycargoebuild -M -d "$(portageq distdir)" -l /var/db/repos/gentoo/metadata/license-mapping.conf)
# new ebuild from scratch:
"${PCE[@]}" -o CAT/PN/PN-VER.ebuild "$SRC"/REPO-VER
# refresh CRATES/LICENSE of an existing ebuild in place (bumps), nothing else changes:
"${PCE[@]}" -C -i CAT/PN/PN-VER.ebuild "$SRC"/REPO-VER
```

It downloads every crate into DISTDIR (writable: you're in the `portage` group).
Then check by hand:
- Minimum Rust: the top-level Cargo.toml rarely tells the whole story; a
  dependency crate's `rust-version` or `edition = "2024"` usually sets it.
  `python3 -B .claude/skills/ebuild-new/scripts/crates_min_rust.py CAT/PN/PN-VER.ebuild`
  scans every crate in CRATES (from DISTDIR) and prints the
  `RUST_MIN_VER="X.Y.Z"` line to put before `inherit cargo`.
- Cargo features → USE flags with `local myfeatures=( $(usev flag) )` +
  `cargo_src_configure`; a feature that no longer exists makes cargo fail.
- System libraries the crates link (`*-sys` crates: openssl, onig, zstd...)
  → DEPEND/RDEPEND.
- Workspace with several binaries: `cargo_src_install --path crates/NAME`.

## Prebuilt binaries (`PN-bin`)

Use when upstream only ships binaries (.deb, AppImage, tarball) or building
from source is impractical (Electron, Flutter). Conventions from the overlay's
existing -bin packages (`net-misc/localsend-bin` is a good model):
- `SRC_URI` per arch: `amd64? ( ... ) arm64? ( ... )`; `KEYWORDS="-* ~amd64 ~arm64"`
  listing only arches upstream ships.
- `RESTRICT="bindist mirror strip"` as the license requires; `S="${WORKDIR}"`
  when unpacking a .deb (`inherit unpacker`).
- `QA_PREBUILT` listing the bundled binaries; `RDEPEND` from the `NEEDED`
  sonames (`scanelf -n` / `readelf -d`) mapped to Gentoo packages, plus the
  .deb's `Depends`.
- Install into `/opt/NAME`, `dosym -r` into `/usr/bin`, `domenu` the .desktop,
  install icons; `inherit xdg desktop`.

## meson / cmake / autotools

- `inherit meson` / `cmake` / plain `econf`. Map upstream options to USE flags
  with `$(meson_use flag option)` / `$(meson_feature flag option)` /
  `-DOPT=$(usex flag)` / `$(use_enable flag)`.
- Read `meson.build` `dependency()` calls / `find_package` / `PKG_CHECK_MODULES`
  for DEPEND, with their version minimums. `pkg-config` lookups need
  `virtual/pkgconfig` in BDEPEND.
- Remove `-Werror`, keep build logs verbose (the eclasses already do).
