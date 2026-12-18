# Copyright 2026 Gentoo Authors
# Distributed under the terms of the GNU General Public License v2

EAPI=8

inherit go-module

DESCRIPTION="Interactive web UI for gRPC, along the lines of Postman"
HOMEPAGE="https://github.com/fullstorydev/grpcui"
SRC_URI="
	https://github.com/fullstorydev/grpcui/archive/v${PV}.tar.gz -> ${P}.tar.gz
	https://github.com/cono/gentoo-portage/releases/download/distfiles/${P}-vendor.tar.xz
"

LICENSE="MIT"
# Dependent licenses
LICENSE+=" Apache-2.0 BSD BSD-2 MIT"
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
