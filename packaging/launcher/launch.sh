#!/bin/sh
# OS Optics launcher for Linux (launch.sh) and macOS (launch.command): starts the OS Optics Viewer, then the
# private runtime with the OS Optics workbench. Every setting below applies to OS Optics' own child processes
# only; the calling shell and the system proxy settings are left as they are.
#
#   ./launch.sh [--workspace DIR] [--no-browser] [--lan-only] [--check] [--print-env] [--exit-after-ready]
#
# LAN model hosts that must bypass an HTTP(S) proxy: one per line in data/oso/lan-model-hosts.txt, or
# OSO_LAN_MODEL_HOSTS=host1,host2. Set OSO_DATA_DIR to keep settings and sessions outside this folder.
set -eu
set -f  # no pathname expansion: NO_PROXY may hold '*'

OSO_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
export OSO_ROOT

oso_die() {
    printf 'OS Optics could not start: %s\n' "$1" >&2
    exit 3
}

case "$(uname -s)" in
    Linux)
        # glibc 2.28 is the minimum: the numpy, scipy and OCP wheels and Node 24 need it.
        glibc=$(getconf GNU_LIBC_VERSION 2>/dev/null | sed -n 's/^glibc //p')
        [ -n "$glibc" ] || oso_die "this Linux system does not use glibc (glibc 2.28 or newer is required)"
        major=${glibc%%.*}
        minor=${glibc#*.}
        minor=${minor%%.*}
        if [ "$major" -lt 2 ] || { [ "$major" -eq 2 ] && [ "$minor" -lt 28 ]; }; then
            oso_die "glibc $glibc is too old; OS Optics needs glibc 2.28 or newer (for example RHEL 8, Debian 10, Ubuntu 20.04)"
        fi
        ;;
    Darwin)
        product=$(sw_vers -productVersion 2>/dev/null || echo 0)
        major=${product%%.*}
        minor=${product#*.}
        minor=${minor%%.*}
        [ "$minor" = "$product" ] && minor=0
        if [ "$major" -lt 13 ] || { [ "$major" -eq 13 ] && [ "$minor" -lt 5 ]; }; then
            oso_die "macOS $product is too old; OS Optics needs macOS 13.5 or newer"
        fi
        # A downloaded folder carries the quarantine attribute, which makes Gatekeeper stop the bundled runtime's
        # binaries one by one. Opening this launcher is the user's consent to run the folder: clear it here, once.
        if xattr -p com.apple.quarantine "$OSO_ROOT/runtime/node/bin/node" >/dev/null 2>&1; then
            printf 'Clearing the macOS download quarantine of %s\n' "$OSO_ROOT"
            xattr -dr com.apple.quarantine "$OSO_ROOT" 2>/dev/null || true
        fi
        ;;
esac

# Never let the caller's Python point the bundled interpreter elsewhere.
unset PYTHONHOME PYTHONPATH

# Proxy bypass: keep every inherited entry, add the IPv4 loopback, localhost and the configured LAN model hosts.
# The OS Optics Python launcher merges the same list again and adds the LAN hosts of the Models page.
oso_np=""
oso_np_add() {
    for oso_item in $(printf '%s' "$1" | tr ',' ' '); do
        oso_lower=$(printf '%s' "$oso_item" | tr '[:upper:]' '[:lower:]')
        case ",$(printf '%s' "$oso_np" | tr '[:upper:]' '[:lower:]')," in
            *",$oso_lower,"*) ;;
            *) oso_np="${oso_np:+$oso_np,}$oso_item" ;;
        esac
    done
}
oso_np_add "${NO_PROXY:-}"
oso_np_add "${no_proxy:-}"
oso_np_add "127.0.0.1,localhost"
oso_data=${OSO_DATA_DIR:-$OSO_ROOT/data}
if [ -f "$oso_data/oso/lan-model-hosts.txt" ]; then
    oso_np_add "$(sed -e 's/#.*//' "$oso_data/oso/lan-model-hosts.txt" | tr '\n' ',')"
fi
oso_np_add "${OSO_LAN_MODEL_HOSTS:-}"
NO_PROXY=$oso_np
no_proxy=$oso_np
export NO_PROXY no_proxy

if [ "${OSO_LAUNCH_DRY_RUN:-}" = "1" ]; then
    # test hook: show what this script hands to the Python launcher
    printf 'NO_PROXY=%s\nno_proxy=%s\nPYTHONHOME=%s\nOSO_ROOT=%s\n' "$NO_PROXY" "$no_proxy" "${PYTHONHOME-<unset>}" "$OSO_ROOT"
    exit 0
fi

oso_python="$OSO_ROOT/runtime/python/bin/python3"
[ -x "$oso_python" ] || oso_die "the bundled Python is missing ($oso_python); extract the whole OS Optics archive again"
exec "$oso_python" -I "$OSO_ROOT/app/launcher/oso_launcher.py" "$@"
