#!/usr/bin/env bash
# A throwaway Gentoo in Docker, for testing this overlay on a machine that is
# not Gentoo (the cloud container of the weekly run).
#
#   gentoo-box.sh up                       create the box (idempotent)
#   gentoo-box.sh test CAT/PN/PF.ebuild [test_ebuild.py options]
#                                          install dependencies, then run ebuild-test
#                                          (runtime ones too: the soname check needs them)
#   gentoo-box.sh baseline CAT/PN-VER      install an existing version, so that
#                                          `test` can diff the installed files
#   gentoo-box.sh run CAT/PN CMD...        run CMD as the normal user in a copy of
#                                          the overlay; CAT/PN is copied back
#   gentoo-box.sh down                     remove the box
#
# Every test/run works on its own copy of the checkout, and only the package
# directory is copied back, so runs for different packages can go in parallel.

set -euo pipefail

BOX=gentoo-box
TREE=gentoo-box-tree
REPO=$(git -C "$(dirname -- "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)
CA=${SSL_CERT_FILE:-/etc/ssl/certs/ca-certificates.crt}
PROXY=${HTTPS_PROXY:-${https_proxy:-}}
BOXCA=/etc/gentoo-box-ca.pem   # not the system bundle: ca-certificates rewrites that

die() { echo "gentoo-box: $*" >&2; exit 2; }
root() { docker exec -i "$BOX" "$@"; }

start_docker() {
	docker info >/dev/null 2>&1 && return
	[[ $EUID -eq 0 ]] || die "the Docker daemon is not running; start it first"
	setsid nohup dockerd >/tmp/dockerd.log 2>&1 </dev/null &
	local i
	for i in {1..30}; do
		docker info >/dev/null 2>&1 && return
		sleep 1
	done
	die "dockerd did not start, see /tmp/dockerd.log"
}

up() {
	start_docker
	if [[ $(docker inspect -f '{{.State.Running}}' "$BOX" 2>/dev/null) == true ]] &&
		root test -e /var/tmp/box-ready; then
		echo "box is up"; return
	fi
	docker rm -f "$BOX" "$TREE" >/dev/null 2>&1 || true
	docker pull -q gentoo/portage:latest
	docker pull -q gentoo/stage3:latest
	docker create --name "$TREE" -v /var/db/repos/gentoo gentoo/portage:latest /bin/true >/dev/null
	# privileged: Portage's own sandboxes need namespaces.
	docker run -d --init --privileged --network host --name "$BOX" --volumes-from "$TREE" \
		${PROXY:+-e HTTPS_PROXY="$PROXY" -e https_proxy="$PROXY"} \
		-e SSL_CERT_FILE=$BOXCA -e CURL_CA_BUNDLE=$BOXCA -e GIT_SSL_CAINFO=$BOXCA -e PIP_CERT=$BOXCA \
		gentoo/stage3:latest sleep infinity >/dev/null
	docker cp -qL "$CA" "$BOX":$BOXCA

	root bash -euo pipefail -s "$PROXY" "$BOXCA" <<-'IN'
		chmod 644 "$2"
		printf '%s\n' "ca_certificate = $2" "verbose = off" >> /etc/wgetrc
		# Most GUI libraries resolve to the binhost's packages only with its USE.
		ln -snf ../../var/db/repos/gentoo/profiles/default/linux/amd64/23.0/desktop \
			/etc/portage/make.profile
		cat >> /etc/portage/make.conf <<-CONF
			MAKEOPTS="-j$(nproc)"
			FEATURES="getbinpkg parallel-fetch"
			ACCEPT_LICENSE="*"
			GENTOO_MIRRORS="https://distfiles.gentoo.org"
		CONF
		[[ -z $1 ]] || echo "https_proxy=\"$1\"" >> /etc/portage/make.conf
		mkdir -p /etc/portage/package.accept_keywords
		echo '*/*::cono ~amd64' > /etc/portage/package.accept_keywords/overlay
		useradd -m -G portage tester
		mkdir -p /var/cache/distfiles /var/tmp/ov
		chown root:portage /var/cache/distfiles
		chmod 2775 /var/cache/distfiles
		chown tester: /var/tmp/ov
		getuto
		emerge --quiet --oneshot --noreplace dev-vcs/git app-portage/portage-utils
		su tester -c 'python3 -m venv ~/venv
			~/venv/bin/pip -q install pkgcheck pycargoebuild
			mkdir ~/bin && ln -s ~/venv/bin/{pkgcheck,pycargoebuild} ~/bin/'
		touch /var/tmp/box-ready
	IN
	echo "box is up"
}

# Copy the checkout to /var/tmp/ov/PN.XXXX in the box; prints that path.
copy_in() { # CAT/PN
	local d
	d=$(root su tester -c "mktemp -d /var/tmp/ov/${1#*/}.XXXXXX")
	tar -C "$REPO" -cf - . | root tar -C "$d" -xf - --no-same-owner
	root chown -R tester: "$d"
	echo "$d"
}

copy_back() { # CAT/PN dir
	local f
	# Files the command deleted (bump.sh prunes old ebuilds) go here as well.
	comm -23 <(cd "$REPO" && find "$1" -type f | sort) \
		<(root bash -c 'cd "$1" && find "$2" -type f | sort' box "$2" "$1") |
		while read -r f; do rm -- "$REPO/$f"; done
	root tar -C "$2" -cf - "$1" | tar -C "$REPO" -xf - --no-same-owner
}

# umask: docker exec's 0000 makes the scratch ROOT world-writable, and Portage
# then refuses its unprivileged mode.
as_user() { # dir CMD...
	local d=$1; shift
	docker exec -i -u tester -w "$d" -e HOME=/home/tester "$BOX" \
		bash -c 'umask 022; PATH=$HOME/bin:$PATH; exec "$@"' box "$@"
}

emerge_locked() { # dir emerge-args...
	local d=$1; shift
	docker exec -i -e PORTDIR_OVERLAY="$d" ${USEFLAGS:+-e USE="$USEFLAGS"} "$BOX" flock /var/tmp/box-emerge.lock \
		emerge --quiet --quiet-build=y --autounmask=y --autounmask-continue=y \
		--binpkg-respect-use=n "$@"   # else one differing flag builds webkit from source
}

in_package() { # CAT/PN function args...: copy in, run, copy back, clean up
	local cpn=$1 d rc=0; shift
	[[ -d $REPO/$cpn ]] || die "no such package: $cpn"
	d=$(copy_in "$cpn")
	"$1" "$d" "${@:2}" || rc=$?
	root test -d "$d/$cpn" || die "$cpn vanished in the box; nothing copied back"
	copy_back "$cpn" "$d"
	root rm -rf "$d"
	return $rc
}

do_test() { # dir ebuild options...
	local d=$1 eb=$2; shift 2
	local cat=${eb%%/*} pf
	pf=$(basename "$eb" .ebuild)
	local i USEFLAGS=
	for ((i = 1; i < $#; i++)); do [[ ${!i} != --use ]] || { ((++i)); USEFLAGS=${!i}; }; done
	as_user "$d" ebuild "$eb" manifest || return 1
	emerge_locked "$d" --onlydeps --with-test-deps=y "=$cat/$pf" ||
		echo "gentoo-box: could not install every dependency; the report names what is missing" >&2
	as_user "$d" python3 -B .claude/skills/ebuild-test/scripts/test_ebuild.py \
		"$eb" --tmpdir /var/tmp "$@"
}

do_baseline() { # dir CAT/PN-VER
	local cpn=${2%-r[0-9]*}
	cpn=${cpn%-*}
	# A new ebuild that is not in the Manifest yet would mask the whole package.
	as_user "$1" bash -c 'ebuild "$(ls "$1"/*.ebuild | tail -1)" manifest' box "$cpn"
	emerge_locked "$1" --oneshot "=$2"
}

cmd=${1:-}; shift || true
case $cmd in
	up) up ;;
	down) docker rm -f "$BOX" "$TREE" >/dev/null 2>&1 || true ;;
	test)
		[[ ${1:-} == */*/*.ebuild ]] || die "usage: test CAT/PN/PF.ebuild [options]"
		in_package "$(dirname "$1")" do_test "$@" ;;
	baseline)
		[[ ${1:-} =~ ^([^/]+/.+)-[0-9][^/]*$ ]] || die "usage: baseline CAT/PN-VER"
		cpn=${BASH_REMATCH[1]}
		[[ -d $REPO/$cpn ]] || cpn=${cpn%-[0-9]*}
		in_package "$cpn" do_baseline "$1" ;;
	run)
		[[ $# -ge 2 ]] || die "usage: run CAT/PN CMD..."
		cpn=$1; shift
		in_package "$cpn" as_user "$@" ;;
	*) sed -n '2,19s/^# \{0,1\}//p' "$0"; exit 2 ;;
esac
