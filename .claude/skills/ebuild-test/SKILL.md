---
name: ebuild-test
description: Use when an ebuild in this Gentoo overlay was written or changed and needs to be proven before commit/push - test build, test phase, install, merge, QA notices, pkgcheck - all as a normal user without root or sudo. Also use when `ebuild ... install` fails with "install: cannot change ownership", when tempted to run qmerge/`ebuild merge`/`emerge` to check a package, or when the user pastes a QA Notice from emerge.
---

# Testing an ebuild without root

One script runs the whole check: overlay policy, `ebuild manifest`, distfile
sanity, `pkgcheck scan`, then `ebuild clean test install merge` into a
throwaway ROOT, and reports QA notices, the merged file list, a diff against
the version installed on this machine, and optional smoke commands.

```bash
python3 -B .claude/skills/ebuild-test/scripts/test_ebuild.py CAT/PN/PN-VER.ebuild \
    --smoke 'PN --version'
```

It ends with `VERDICT: PASS | WARN | FAIL`. Treat it as the gate: **nothing is
committed or pushed on FAIL**, and every WARN item is either fixed or named in
your report to the user with the reason it is acceptable.

## Why no root is needed

Portage enters *unprivileged mode* on its own when `ROOT` is a directory the
current user can write: install ownership becomes your uid, so `dobin`/`doins`
stop failing on chown, and the full `src_install` → install-QA → merge →
`pkg_postinst` path runs. The script sets `ROOT` and `PORTAGE_TMPDIR` to a
fresh `mktemp -d` dir and deletes it after a passing run.

That is also why the install-time QA checks (e.g. *"found go.mod file which
specifies go 1.25.0, update BDEPEND"*) show up here and not in a plain
`ebuild ... compile`.

## Options

| Need | Flag |
|---|---|
| Prove the binary runs | `--smoke 'CMD'` (repeatable; merged ROOT is first on `PATH`/`LD_LIBRARY_PATH`) |
| Exercise optional features | `--use 'pdf -sixel'` (run once per meaningful flag set) |
| Package has no usable tests / tests need network | `--no-test`, and say so in the report |
| Inspect the build afterwards (work/, meson-logs, test binaries) | `--keep` (sets FEATURES=keepwork; the build dir is always kept on FAIL) |
| Quick lint only | `--no-build` |
| Big build, small `/tmp` | `--tmpdir /var/tmp` or any roomy dir you own |

Smoke commands get no TTY and time out after 120 s: use the program's own
version/help flag (Go tools using the stdlib `flag` package spell it
`-version`), or a non-interactive subcommand; a TUI that probes the terminal
will hang.

## Reading the report

- **QA notices** are what users see on `emerge`. Fix them; the common ones:
  go.mod/BDEPEND mismatch → copy the version it prints; *EGO_SUM deprecated* →
  switch to a vendor tarball (see ebuild-new); missing `RUST_MIN_VER`.
- **"Unresolved soname dependencies"** is dropped automatically when the host
  provides every soname (the scratch ROOT is just empty). If it survives, the
  library really is missing: add the dependency.
- **"file list vs installed"**: files that vanished since the installed version
  are a WARN. Expected for renamed docs; unexpected for binaries, completions,
  desktop files.
- **pkgcheck**: overlay-irrelevant keywords (UnstableOnly, RedundantVersion...)
  are filtered; everything else shown is real. It needs `profiles/repo_name`
  in the overlay, or it silently scans ::gentoo's package of the same name;
  the script fails if that file is missing.
- **"Manifest was stale and has been regenerated"**: the Manifest changed; stage it.
- `error: could not lock config file /etc/gitconfig` at the start of the log is
  Portage's git module, harmless.

## Never

- `sudo`, `qmerge`, `emerge`, or `ebuild ... merge`/`qmerge` without a scratch
  `ROOT`: that writes to the live system. The real install happens later, by
  the user, after `emaint sync -r cono`.
- Running the test against `/var/db/repos/cono`: test the git checkout.
- Declaring "builds fine" from `ebuild ... compile` alone: the QA checks that
  bite users run at install time.

## Missing build dependencies

Before building, the script resolves DEPEND+BDEPEND for the effective USE
(including `test` when tests are on) against the packages installed on this
host, and fails in a second if any are missing, naming them. Building cannot
succeed then; don't try to work around it. Either:
- test on another of the user's Gentoo machines that has them (below), or
- tell the user which packages are missing and let them decide whether to
  install them (they run `emerge`; you never do).

If only `test`-conditional deps are missing, `--no-test` gets the build through;
say in the report that tests did not run and why.

**Coupled bumps** (the new version needs a new version of another overlay
package that is not installed yet, e.g. openvpn3-linux pinning
`=dev-libs/openvpn3-core-X*`): test the dependency first with `--keep`, then
build the dependent package against its merged tree, pointing the build at it
through the eclass's user variables (`MYMESONARGS`, `MYCMAKEARGS`,
`EXTRA_ECONF`) and skipping the pre-check that would rightly refuse:

```bash
MYMESONARGS="-Dopenvpn3_core_path=$KEPT/root/usr/include" \
  python3 -B .claude/skills/ebuild-test/scripts/test_ebuild.py CAT/PN/PN-VER.ebuild --no-depcheck
```

Say in the report that the dependency was supplied this way; the user installs
both in one emerge.

## Testing on another machine

The user runs this overlay on several Gentoo machines; ask which one when the
local host lacks dependencies or a different arch matters. Copy the checkout
(it includes these skills) to a throwaway dir there and run the script there;
never build in, or write to, the user's own checkout on that machine.

```bash
H=user@host     # ask the user; use /usr/bin/ssh (in zsh `ssh` is a kitty kitten needing a TTY)
rsync -a --delete --exclude .git -e /usr/bin/ssh ./ "$H":/var/tmp/ebuild-test-overlay/
/usr/bin/ssh "$H" 'cd /var/tmp/ebuild-test-overlay && python3 -B .claude/skills/ebuild-test/scripts/test_ebuild.py CAT/PN/PN-VER.ebuild --smoke "PN --version"'
/usr/bin/ssh "$H" 'chmod -R u+w /var/tmp/ebuild-test-overlay; rm -rf /var/tmp/ebuild-test-overlay'
```

The script regenerates the Manifest of the copy there; that copy is thrown
away, the Manifest you commit is the local one.

## When the test phase fails

Portage runs tests with no D-Bus session (`DBUS_SESSION_BUS_ADDRESS` is
unset), no display, and the network sandboxed. Tests that need one of those
fail the same way for every user who has `FEATURES=test`, so fix it in the
ebuild instead of reaching for `--no-test`:

| Test needs | In the ebuild |
|---|---|
| D-Bus session bus | `BDEPEND="test? ( sys-apps/dbus )"` and wrap: `dbus-run-session -- meson_src_test` (or the eclass test call) |
| X/Wayland display | `inherit virtx`; `virtx meson_src_test` |
| network | `PROPERTIES="test_network"` + `RESTRICT="test"`, or `-skip`/deselect those tests |
| a few unrelated broken upstream tests | skip just those, with a comment why |

Only when none of that works: `RESTRICT="test"` with a comment, and say so in
the report.

## When the build fails

The log path is in the report; read the `== error lines` and `== build failure`
sections first, then the log around them. Checksum failures right after
editing mean the Manifest is stale (`ebuild X manifest`). Go `checksum
mismatch` / `SECURITY ERROR` usually means a distfile is an HTML error page:
the script names it; delete it and regenerate with `ebuild --force X manifest`
(plain `manifest` keeps the old digest).
