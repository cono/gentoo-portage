# Copyright 2026 Gentoo Authors
# Distributed under the terms of the GNU General Public License v2

EAPI=8

inherit desktop unpacker xdg

DESCRIPTION="An open-source cross-platform alternative to AirDrop"
HOMEPAGE="https://localsend.org/
	https://github.com/localsend/localsend"
SRC_URI="
	amd64? ( https://github.com/localsend/localsend/releases/download/v${PV}/LocalSend-${PV}-linux-x86-64.deb )
	arm64? ( https://github.com/localsend/localsend/releases/download/v${PV}/LocalSend-${PV}-linux-arm-64.deb )
"
S="${WORKDIR}"

LICENSE="MIT"
SLOT="0"
KEYWORDS="-* amd64 ~arm64"
RESTRICT="bindist mirror"

RDEPEND="
	app-accessibility/at-spi2-core:2
	dev-libs/ayatana-ido
	dev-libs/glib:2
	dev-libs/libayatana-appindicator
	dev-libs/libayatana-indicator
	dev-libs/libdbusmenu[gtk3]
	media-libs/fontconfig
	media-libs/harfbuzz
	media-libs/libepoxy
	media-libs/libglvnd
	x11-libs/cairo
	x11-libs/gdk-pixbuf:2
	x11-libs/gtk+:3[wayland,X]
	x11-libs/pango
	x11-misc/xdg-user-dirs
"

QA_PREBUILT="
	opt/localsend_app/localsend_app
	opt/localsend_app/lib/*.so
"
# libdartjni.so (package:jni) links libjvm.so for the Android/JVM bridge,
# which is never used on desktop Linux.
REQUIRES_EXCLUDE="libjvm.so"

src_install() {
	insinto /opt
	doins -r opt/localsend_app
	fperms +x /opt/localsend_app/localsend_app

	# org.localsend.localsend_app.desktop in the x86-64 .deb, still
	# localsend_app.desktop in the arm-64 one; the content is the same.
	domenu usr/share/applications/*.desktop

	insinto /usr/share/icons
	doins -r usr/share/icons/hicolor

	# The .desktop file calls "localsend_app"; the Flutter binary resolves
	# its bundled data/ and lib/ via the real path, so a symlink is enough.
	dosym -r /opt/localsend_app/localsend_app /usr/bin/localsend_app
	dosym -r /opt/localsend_app/localsend_app /usr/bin/localsend
}
