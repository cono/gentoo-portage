---
name: ebuild-new
description: Use when adding a package that does not exist yet in this Gentoo overlay - "add this: <github url>", "package X for gentoo", "write an ebuild for X" - including choosing the category, writing the ebuild and metadata.xml, Go vendor tarballs, Rust CRATES via pycargoebuild, and prebuilt -bin packages.
---

# Writing a new ebuild for this overlay

The overlay is the git checkout you are in (`metadata/layout.conf`,
`repo-name = cono`), public on GitHub, consumed on several machines (x86-64
of various generations, plus arm64) via `emaint sync -r cono`.

## Workflow

1. **Check it isn't packaged already**: `ls -d /var/db/repos/gentoo/*/PN`
   (and `eix PN`). If ::gentoo has it, tell the user before duplicating it.
2. **Read upstream before writing**: latest release tag, build system, how
   upstream builds release binaries (Makefile, `.goreleaser.yml`, CI release
   workflow - copy their ldflags/features/version stamping), license file,
   whether it ships `vendor/` or a `Cargo.lock`, toolchain minimum
   (`go` directive, `rust-version`).
3. **Pick the category** by what neighbours in ::gentoo use for similar tools
   (`ls /var/db/repos/gentoo/net-misc` etc.); the sibling of an existing
   package goes next to it.
4. **Write the ebuild** from the skeleton below plus the ecosystem section in
   [ecosystems.md](ecosystems.md) (Go, Rust, -bin, meson/cmake/autotools).
5. **Write metadata.xml** (template below).
6. `ebuild PN-VER.ebuild manifest` - generates the thick Manifest (DIST +
   EBUILD + MISC lines). Never hand-edit the Manifest.
7. **Test**: `python3 -B .claude/skills/ebuild-test/scripts/test_ebuild.py
   CAT/PN/PN-VER.ebuild --smoke 'PN --version'` (see the ebuild-test skill).
   Iterate until PASS, or WARN with every item explained.
8. **Publish** (section below).

## Skeleton

```bash
# Copyright 2026 Gentoo Authors
# Distributed under the terms of the GNU General Public License v2

EAPI=8

inherit go-module

DESCRIPTION="One line, under 80 chars, no package name at the start"
HOMEPAGE="https://github.com/OWNER/REPO"
SRC_URI="https://github.com/OWNER/REPO/archive/v${PV}.tar.gz -> ${P}.tar.gz"

LICENSE="MIT"
SLOT="0"
KEYWORDS="~amd64 ~arm64"

BDEPEND=">=dev-lang/go-1.25.0"

src_compile() {
	ego build -o bin/${PN} -ldflags "-X main.version=v${PV}" ./cmd/${PN}
}

src_test() {
	ego test ./...
}

src_install() {
	dobin bin/${PN}
	einstalldocs
}
```

Rules that bite (from the devmanual and the QA checks):
- Header year is the current year. Tabs, no trailing whitespace. EAPI 8.
- `KEYWORDS` start as `~arch` for a new package (the user decides when to
  stabilise; some packages here are keyworded stable on purpose). Add
  `~arm64` when the package builds from portable source (Go, Rust, plain C)
  or upstream ships an arm64 binary; tell the user arm64 was not built here.
- `LICENSE` names must exist in `/var/db/repos/gentoo/licenses/` (`BSD` is
  3-clause, `BSD-2` is 2-clause). Statically linked deps (Go, Rust) add a
  `# Dependent licenses` / `LICENSE+=" ..."` line.
- `S` only when it differs from `${WORKDIR}/${P}`. Don't redefine P/PN/PV;
  use `MY_PN`/`MY_P`.
- Build tools → `BDEPEND`; libraries linked against → `DEPEND` *and*
  `RDEPEND`; runtime-only → `RDEPEND`. Toolchain minimums go in `BDEPEND`
  exactly as the build files state them (`>=dev-lang/go-1.25.0`, not `1.25`).
- Upstream tests that fail for reasons unrelated to packaging: skip that one
  test with a comment saying why; don't `RESTRICT=test` the whole suite.
- Patches go in `files/${P}-what.patch` and `PATCHES=( ... )`.

## metadata.xml

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE pkgmetadata SYSTEM "https://www.gentoo.org/dtd/metadata.dtd">
<pkgmetadata>
	<maintainer type="person">
		<email>q@cono.org.ua</email>
	</maintainer>
	<longdescription>
		Two or three sentences on what it is and does.
	</longdescription>
	<use>
		<flag name="pdf">Export presentations to PDF via <pkg>dev-python/weasyprint</pkg></flag>
	</use>
	<upstream>
		<remote-id type="github">OWNER/REPO</remote-id>
	</upstream>
</pkgmetadata>
```

The maintainer email is **always `q@cono.org.ua`**, never a work or git-config
address: the repo is public. Omit `<use>` when there are no local USE flags.
Keep `<remote-id>`: the ebuild-bump tooling reads it.

## Publishing

Only after the test script passes:

1. If the ebuild uses a Go vendor tarball: `python3 -B
   .claude/skills/ebuild-new/scripts/go_vendor.py CAT/PN/PN-VER.ebuild
   --upload`. It publishes to the overlay's `distfiles` release and verifies
   the download is byte-identical. Upload **before** pushing, or every machine
   that syncs gets a fetch failure.
2. `git add CAT/PN` and commit:
   `CAT/PN: new package, add VER` - body: what it is, anything non-obvious
   (vendor tarball, skipped test and why, untested arm64), and the
   `Co-Authored-By:` trailer.
3. `git push` to `master`.
4. Tell the user it reaches emerge after `sudo emaint sync -r cono`.

Never write to `/var/db/repos/cono` and never use `sudo` yourself.
