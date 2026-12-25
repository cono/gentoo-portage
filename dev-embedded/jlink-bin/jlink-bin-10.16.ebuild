# Copyright 2026 Gentoo Authors
# Distributed under the terms of the GNU General Public License v2

EAPI=8

inherit udev

MY_P="JLink_Linux_V${PV/./}_x86_64"

DESCRIPTION="Tools, GDB server and SDK library for SEGGER J-Link debug probes"
HOMEPAGE="https://www.segger.com/downloads/jlink/"
SRC_URI="${MY_P}.tgz"
S="${WORKDIR}/${MY_P}"

LICENSE="all-rights-reserved"
SLOT="0"
KEYWORDS="-* amd64"
# The download URL answers with a Terms of Use form until it is accepted.
RESTRICT="bindist fetch mirror strip"

# Qt 4 is bundled; the X11 and font libraries are what it links against.
# libudev is dlopen()ed by libjlinkarm.so.
RDEPEND="
	media-libs/fontconfig
	media-libs/freetype:2
	virtual/libudev
	x11-libs/libICE
	x11-libs/libSM
	x11-libs/libX11
	x11-libs/libXcursor
	x11-libs/libXfixes
	x11-libs/libXrandr
	x11-libs/libXrender
"

QA_PREBUILT="opt/SEGGER/JLink/*"

pkg_nofetch() {
	einfo "SEGGER requires accepting its Terms of Use before downloading."
	einfo "Open this page in a browser, accept the terms and download the file:"
	einfo "    https://www.segger.com/downloads/jlink/${MY_P}.tgz"
	einfo "then place it, named exactly ${MY_P}.tgz, in your DISTDIR directory."
	einfo
	einfo "If the file is only a few KiB, it is the terms page, not the archive."
}

src_install() {
	udev_dorules 99-jlink.rules

	# The binaries look for their libraries in this exact directory.
	dodir /opt/SEGGER/JLink
	cp -a . "${ED}"/opt/SEGGER/JLink || die
	rm "${ED}"/opt/SEGGER/JLink/99-jlink.rules || die

	# Upstream's *Exe programs plus the suffix-less aliases pointing at them.
	local f
	for f in *; do
		if [[ ${f} == *Exe || ( -L ${f} && $(readlink "${f}") == *Exe ) ]]; then
			dosym -r /opt/SEGGER/JLink/"${f}" /usr/bin/"${f}"
		fi
	done
}

pkg_postinst() {
	udev_reload

	elog "Reconnect a J-Link that is already plugged in, so that the new udev"
	elog "rules give regular users access to it."
}

pkg_postrm() {
	udev_reload
}
