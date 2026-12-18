# Copyright 2026 Gentoo Authors
# Distributed under the terms of the GNU General Public License v2

EAPI=8

inherit go-module

DESCRIPTION="Like cURL, but for gRPC: command-line tool for interacting with gRPC servers"
HOMEPAGE="https://github.com/fullstorydev/grpcurl"

SRC_URI="
	https://github.com/fullstorydev/grpcurl/archive/v${PV}.tar.gz -> ${P}.tar.gz
	https://github.com/cono/gentoo-portage/releases/download/distfiles/${P}-vendor.tar.xz
"

LICENSE="MIT"
# Dependent licenses
LICENSE+=" Apache-2.0 BSD MIT"
SLOT="0"
KEYWORDS="~amd64 ~arm64"

BDEPEND=">=dev-lang/go-1.25.0"

src_compile() {
	ego build -o bin/${PN} -ldflags "-X main.version=v${PV}" ./cmd/${PN}
}

src_test() {
	# TestHandler passes a nil io.Reader to json.NewDecoder, which panics
	# with the encoding/json v2 implementation in newer Go releases.
	ego test -skip "^TestHandler$" ./...
}

src_install() {
	dobin bin/${PN}
	einstalldocs
}
