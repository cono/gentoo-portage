# Copyright 2026 Gentoo Authors
# Distributed under the terms of the GNU General Public License v2

EAPI=8

inherit desktop xdg

MY_PN="${PN%-bin}"
MY_P="FBReader_Book_Reader-x86_64-${PV}"

DESCRIPTION="E-book reader for EPUB, FB2, MOBI and comic book archives"
HOMEPAGE="https://fbreader.org/linux"
SRC_URI="https://fbreader.org/static/packages/linux/${MY_P}.AppImage"
S="${WORKDIR}/squashfs-root"

LICENSE="all-rights-reserved"
SLOT="0"
# Upstream also ships an aarch64 AppImage, but it is a different build
# (Fedora 38 base, no Wayland plugins, other system libraries).
KEYWORDS="-* ~amd64"
IUSE="speech"
RESTRICT="bindist mirror strip"

# The AppImage payload is a zstd-compressed squashfs.
BDEPEND="sys-fs/squashfs-tools[zstd]"

# Qt 6, ffmpeg, ICU, OpenSSL, glib, xcb and wayland client libs are all
# bundled under /opt/fbreader/lib. These are the libraries the bundle
# expects from the host system.
RDEPEND="
	dev-libs/libgpg-error
	media-libs/fontconfig
	media-libs/freetype:2
	media-libs/libglvnd[X]
	sys-devel/gcc
	sys-fs/e2fsprogs
	virtual/zlib
	x11-libs/libX11
	x11-libs/libxcb
	speech? ( app-accessibility/speech-dispatcher )
"

QA_PREBUILT="opt/${MY_PN}/*"

src_unpack() {
	local appimage="${DISTDIR}/${MY_P}.AppImage"

	# A type 2 AppImage is a static ELF runtime with the squashfs image
	# appended right after the runtime's section header table. Unpack it
	# directly instead of executing the AppImage.
	local shoff shentsize shnum
	shoff=$(od -An -t u8 -j 40 -N 8 "${appimage}") || die
	shentsize=$(od -An -t u2 -j 58 -N 2 "${appimage}") || die
	shnum=$(od -An -t u2 -j 60 -N 2 "${appimage}") || die

	unsquashfs -no-progress -quiet -no-xattrs \
		-o $(( shoff + shentsize * shnum )) \
		-d "${S}" "${appimage}" || die
}

src_prepare() {
	default

	# Use the system C++ runtime. The bundled one is from GCC 10 and,
	# loaded first through the RPATH, breaks Mesa drivers that need a
	# newer GLIBCXX.
	rm usr/lib/{libstdc++.so.6,libgcc_s.so.1} || die

	if ! use speech; then
		rm -r usr/plugins/texttospeech || die
	fi

	sed -i -e 's/^Exec=FBReader/Exec=fbreader/' \
		usr/share/applications/${MY_PN}.desktop || die
}

src_install() {
	# bin/qt.conf points Qt at ../plugins, so keep upstream's layout.
	local dest=/opt/${MY_PN}
	dodir ${dest}/share/doc
	cp -a usr/{bin,lib,plugins} "${ED}${dest}" || die
	# Licenses and build records of the bundled libraries.
	cp -a usr/share/doc/${MY_PN} "${ED}${dest}"/share/doc || die

	# Same environment the AppImage's AppRun sets up.
	newbin - ${MY_PN} <<-EOF
		#!/bin/sh
		export QT_MEDIA_BACKEND=ffmpeg
		case "\${XDG_CURRENT_DESKTOP}" in
			*GNOME*|*gnome*|*XFCE*)
				export QT_QPA_PLATFORMTHEME="\${QT_QPA_PLATFORMTHEME:-xdgdesktopportal}"
				;;
		esac
		exec ${EPREFIX}${dest}/bin/FBReader "\$@"
	EOF

	domenu usr/share/applications/${MY_PN}.desktop

	local size
	for size in 16 32 64 128 256 512; do
		doicon -s ${size} usr/share/icons/hicolor/${size}x${size}/apps/${MY_PN}.png
	done
	doicon -s scalable usr/share/icons/hicolor/scalable/apps/${MY_PN}.svg

	# Readium LCP license-status MIME type.
	insinto /usr/share/mime/packages
	doins usr/share/mime/packages/lcpl-mime.xml
}

pkg_postinst() {
	xdg_pkg_postinst

	if [[ -z ${REPLACING_VERSIONS} ]]; then
		elog "FBReader checks fbreader.org for new versions and offers the"
		elog "AppImage download. Ignore it and update ${PN} with your regular"
		elog "@world upgrades instead."
	fi
}
