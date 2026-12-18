# Copyright 1999-2026 Gentoo Authors
# Distributed under the terms of the GNU General Public License v2

EAPI=8

# openvpn3-linux ships a Python "openvpn3" D-Bus binding module. meson installs
# it into whichever python3 is found on PATH, so pin it to a single Python
# target: this records a PYTHON_SINGLE_TARGET USE flag and makes the package
# rebuild on Python upgrades instead of orphaning the module in an old site dir.
PYTHON_COMPAT=( python3_{11..14} )

inherit flag-o-matic meson python-single-r1 systemd toolchain-funcs

DESCRIPTION="OpenVPN 3 Linux - Next generation OpenVPN client"
HOMEPAGE="https://github.com/OpenVPN/openvpn3-linux"

if [[ ${PV} == "9999" ]]; then
	EGIT_REPO_URI="https://github.com/OpenVPN/openvpn3-linux.git"
	inherit git-r3
else
	SRC_URI="https://github.com/OpenVPN/openvpn3-linux/archive/v${PV}.tar.gz -> ${P}.tar.gz"
	KEYWORDS="~amd64 ~arm64"
fi

LICENSE="AGPL-3"
SLOT="0"

IUSE="bash-completion dco man selinux systemd test"
RESTRICT="!test? ( test )"

REQUIRED_USE="
	${PYTHON_REQUIRED_USE}
	systemd? ( || ( systemd ) )
"

RDEPEND="
	${PYTHON_DEPS}
	$(python_gen_cond_dep '
		dev-python/dbus-python[${PYTHON_USEDEP}]
		dev-python/pygobject:3[${PYTHON_USEDEP}]
		dev-python/pyopenssl[${PYTHON_USEDEP}]
	')
	acct-group/openvpn
	acct-user/openvpn
	dev-cpp/asio
	<dev-libs/gdbuspp-4:=
	dev-libs/glib:2
	dev-libs/jsoncpp:=
	dev-libs/libfmt:=
	=dev-libs/openvpn3-core-3.11.8*
	dev-libs/openssl:=
	dev-libs/tinyxml2:=
	dev-libs/libnl:3
	sys-libs/libcap-ng
	sys-apps/util-linux
	dco? ( >=net-vpn/ovpn-dco-0.2 )
	selinux? ( sec-policy/selinux-openvpn )
	systemd? ( sys-apps/systemd )
"

DEPEND="
	${RDEPEND}
	test? ( dev-cpp/gtest )
"

BDEPEND="
	dev-build/meson
	virtual/pkgconfig
	sys-devel/gcc:=[cxx]
	man? ( dev-python/docutils )
"

PATCHES=(
	# Upstream 6af3e0f (not in the 27.x tags): USE=-dco did not compile
	"${FILESDIR}"/${P}-fix-non-dco-build.patch
)

pkg_setup() {
	# Check for C++17 support
	if [[ ${MERGE_TYPE} != binary ]]; then
		if tc-is-gcc && [[ $(gcc-major-version) -lt 7 ]]; then
			die "OpenVPN 3 Linux requires GCC 7 or later for C++17 support"
		fi
	fi
}

src_prepare() {
	default

	# fmt comes from a meson wrap that downloads at configure time; use the
	# system library instead (Gentoo's meson runs with wrap downloads off).
	sed -i \
		-e "/^libfmt = subproject('fmt'/d" \
		-e "s|^dep_libfmt = libfmt.get_variable('fmt_header_only_dep')|dep_libfmt = dependency('fmt')|" \
		meson.build || die
	grep -q "^dep_libfmt = dependency('fmt')" meson.build || die "fmt unbundling sed failed"

	# gdbuspp built from GitHub's archive has no version.txt, so its .pc
	# carries an empty Version and meson cannot evaluate "< 4". RDEPEND
	# enforces <dev-libs/gdbuspp-4 already.
	sed -i "s|dependency('gdbuspp', version: '< 4')|dependency('gdbuspp')|" meson.build || die
	grep -q "dependency('gdbuspp')," meson.build || die "gdbuspp sed failed"

	# The client compiles one core source file by a path into the git
	# submodule; point it at the installed dev-libs/openvpn3-core instead.
	local submodule_src="'../../openvpn3-core/openvpn/crypto/data_epoch.cpp'"
	local system_src="get_option('openvpn3_core_path') / 'openvpn/crypto/data_epoch.cpp'"
	sed -i "s|${submodule_src}|${system_src}|" src/client/meson.build || die
	grep -q "openvpn3_core_path') / 'openvpn/crypto/data_epoch.cpp'" src/client/meson.build \
		|| die "data_epoch.cpp path sed failed"

	# Ensure build-version.h is available in src/ directory
	# The meson build system expects this for tarball builds
	if [[ ! -f src/build-version.h ]]; then
		einfo "Creating minimal build-version.h file"
		cat > src/build-version.h <<-EOF
		#ifndef OPENVPN3_LINUX_BUILD_VERSION_H
		#define OPENVPN3_LINUX_BUILD_VERSION_H
		#define PACKAGE_VERSION "${PV}"
		#define PACKAGE_NAME "OpenVPN3/Linux"
		#define PACKAGE_GUIVERSION "${PV}"
		#define OPENVPN3_LINUX_VERSION "${PV}"
		#endif
		EOF
	fi
}

src_configure() {
	# GCC 14+ no longer transitively pulls in <cstdint>, so the many uintN_t
	# uses spread across the tree fail with "uint32_t does not name a type".
	# Force-include it everywhere instead of patching 60+ source files.
	append-cxxflags -include cstdint

	# Put the selected interpreter first on PATH so meson's
	# find_installation('python3') resolves to it and installs the openvpn3
	# module into that target's site-packages.
	python_setup

	local emesonargs=(
		$(meson_feature bash-completion)
		$(meson_feature man generate-man)
		$(meson_feature selinux)
		$(meson_feature dco)
		$(meson_feature test unit_tests)
		-Dwerror=false
		-Dasio_path=/usr
		-Dopenvpn3_core_path=/usr/include
		-Ddocdir="${EPREFIX}/usr/share/doc/${PF}"
		--prefix=/usr
		--sysconfdir=/etc
		--localstatedir=/var
	)

	# Set systemd paths if systemd is enabled
	if use systemd; then
		emesonargs+=(
			-Dsystemd_system_unit_dir="$(systemd_get_systemunitdir)"
			-Dsystemd_user_unit_dir="$(systemd_get_userunitdir)"
		)
	fi

	meson_src_configure
}

src_compile() {
	meson_src_compile
}

src_test() {
	meson_src_test
}

src_install() {
	meson_src_install

	# meson installs README.md, QUICK-START.md and the D-Bus docs into docdir
	if use man; then
		dodoc docs/man/*.rst
	fi

	# Create necessary directories. meson's install script mkdirs
	# configs/, but Portage prunes empty directories from the image, so
	# keepdir it explicitly. Without it openvpn3-service-configmgr cannot
	# open its --state-dir and persistent imports fail with
	# "Service is inaccessible".
	keepdir /etc/openvpn3
	keepdir /var/lib/openvpn3/configs

	# Match the ownership/mode that `openvpn3-admin init-config` enforces
	fowners openvpn:openvpn /var/lib/openvpn3 /var/lib/openvpn3/configs
	fperms 0750 /var/lib/openvpn3 /var/lib/openvpn3/configs
}

pkg_postinst() {
	elog "OpenVPN 3 Linux has been installed."
	elog ""
	elog "To get started, see the quick start guide:"
	elog "  https://github.com/OpenVPN/openvpn3-linux/blob/master/QUICK-START.md"
	elog ""
	elog "Configuration files should be placed in /etc/openvpn3/"
	elog ""
	elog "OpenVPN 3 Linux provides these main utilities:"
	elog "  - openvpn3: Modern command-line interface"
	elog "  - openvpn2: Compatible interface similar to OpenVPN 2.x"
	elog "  - openvpn3-admin: Administrative interface (requires root)"
	elog ""

	if use systemd; then
		elog "Systemd service files have been installed. You can enable"
		elog "the OpenVPN 3 services with:"
		elog "  systemctl enable --now openvpn3-autoload"
	fi

	if use dco; then
		elog ""
		elog "Data Channel Offload (DCO) support is enabled."
		elog "Make sure you have the ovpn-dco kernel module loaded:"
		elog "  modprobe ovpn-dco"
	fi

	elog ""
	elog "For D-Bus integration to work properly, you may need to restart"
	elog "the D-Bus service or reboot the system."

	# The services are D-Bus activated and long-lived: emerge replaces the
	# binaries, but a running netcfg/log service stays the old version.
	# Its D-Bus API can differ from the new client's (24 -> 27 changed the
	# AddNetworks signature), so routes silently fail to apply.
	if [[ -n ${REPLACING_VERSIONS} ]]; then
		ewarn ""
		ewarn "Running OpenVPN 3 services keep using the old version until they"
		ewarn "restart, and a new client talking to an old service can connect"
		ewarn "without installing any routes. Disconnect all sessions; the"
		ewarn "services then exit on their own once idle (netcfg after 5,"
		ewarn "log after 10 minutes). To stop them right away instead:"
		ewarn "  kill \$(pgrep -f '^${EPREFIX}/usr/libexec/openvpn3-linux/openvpn3-service-')"
		ewarn "as root. They start again, in the new version, on the next connect."
	fi
}
