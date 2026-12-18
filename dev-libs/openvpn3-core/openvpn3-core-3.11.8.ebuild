# Copyright 1999-2026 Gentoo Authors
# Distributed under the terms of the GNU General Public License v2

EAPI=8

DESCRIPTION="OpenVPN 3 Core Library - C++ library for OpenVPN 3 client"
HOMEPAGE="https://github.com/OpenVPN/openvpn3"

if [[ ${PV} == "9999" ]]; then
	EGIT_REPO_URI="https://github.com/OpenVPN/openvpn3.git"
	inherit git-r3
else
	SRC_URI="https://github.com/OpenVPN/openvpn3/archive/release/${PV}.tar.gz -> ${P}.tar.gz"
	S="${WORKDIR}/openvpn3-release-${PV}"
	KEYWORDS="~amd64 ~arm64 ~x86"
fi

# Upstream: AGPL-3.0-only (with an OpenSSL linking exception) or MPL-2.0.
LICENSE="|| ( AGPL-3 MPL-2.0 )"
SLOT="0"

# The recursively-installed test tree includes OpenVPN's vendored Snappy test
# corpus, which contains foreign-arch ELF sample files (e.g. comp-testdata/sum,
# a SPARC binary with a writable+executable PT_LOAD segment) used only as
# compression input and never executed. Whitelist them from the WX-segment QA
# check (QA_WX_LOAD, not QA_EXECSTACK: the RWX is in PT_LOAD, not the stack).
QA_WX_LOAD="usr/include/test/unittests/comp-testdata/*"
# The same SPARC sample "needs" Solaris' libc.so.1; it is data, not a program.
REQUIRES_EXCLUDE="libc.so.1"

RDEPEND="
	dev-cpp/asio
	dev-libs/openssl:=
"
DEPEND="${RDEPEND}"

# Header-only as consumed by openvpn3-linux: the sources are installed as-is
# (including .cpp files such as openvpn/crypto/data_epoch.cpp, which
# openvpn3-linux compiles itself). Upstream's CMakeLists has no install rules,
# so there is nothing to configure or build.
src_configure() { :; }
src_compile() { :; }

src_install() {
	doheader -r openvpn client
	# openvpn3-linux builds parts of the core's test tree
	doheader -r test

	dodoc README.md

	cat > "${T}"/openvpn3-core.pc <<-EOF || die
	prefix=${EPREFIX}/usr
	includedir=\${prefix}/include

	Name: openvpn3-core
	Description: OpenVPN 3 Core Library
	Version: ${PV}
	Cflags: -I\${includedir}
	EOF

	insinto /usr/$(get_libdir)/pkgconfig
	doins "${T}"/openvpn3-core.pc
}
