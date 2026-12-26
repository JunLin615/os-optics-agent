#!/bin/sh
# OS Optics launcher for Linux (launch.sh) and macOS (launch.command): starts the OS Optics Viewer and the
# private runtime with the OS Optics workbench. Every setting below applies to OS Optics' own child processes
# only; the calling shell and the system proxy settings are left as they are.
#
#   ./launch.sh [--workspace DIR] [--no-browser] [--lan-only] [--check] [--print-env] [--exit-after-ready]
#   ./launch.sh --print-paths [--workspace DIR]   (where your settings, skills and sessions are kept, as JSON)
#   ./launch.sh [--data-dir DIR] [--workspace DIR] [--lan-only] --headless [--json] TASK
#
# LAN model hosts that must bypass an HTTP(S) proxy: one per line in data/oso/lan-model-hosts.txt, or
# OSO_LAN_MODEL_HOSTS=host1,host2. Set OSO_DATA_DIR to keep settings and sessions outside this folder.
# Messages follow the locale (LANGUAGE, LC_ALL, LC_MESSAGES, LANG); OSO_LANG=en or OSO_LANG=zh-CN chooses.
set -eu
set -f  # no pathname expansion: NO_PROXY may hold '*'

oso_self=$0
while [ -L "$oso_self" ]; do  # called through a symbolic link; macOS before 12.3 has no readlink -f
    oso_link=$(readlink "$oso_self")
    case "$oso_link" in
        /*) oso_self=$oso_link ;;
        *) oso_self=$(dirname -- "$oso_self")/$oso_link ;;
    esac
done
# -P: a relative link (../oso/launch.sh) starts from the real folder it lies in, not from a link to that folder
OSO_ROOT=$(CDPATH= cd -P -- "$(dirname -- "$oso_self")" && pwd -P)
export OSO_ROOT

# Message language, as the Python launcher chooses it: the first of these that is set and not C or POSIX decides;
# any Chinese locale reads Simplified Chinese, everything else English.
# This shell reads the locale variables only; the Python launcher also reads the macOS AppleLanguages setting.
oso_zh=0
for oso_l in "${OSO_LANG:-}" "${LANGUAGE:-}" "${LC_ALL:-}" "${LC_MESSAGES:-}" "${LANG:-}"; do
    case "$oso_l" in
        ''|C|C.*|POSIX|POSIX.*) continue ;;
        zh|zh[-_.:@]*|ZH*|cn|CN) oso_zh=1 ;;
    esac
    break
done

# oso_die "English message" "Chinese message" "what to try (English)" "what to try (Chinese)"
oso_die() {
    if [ "$oso_zh" = 1 ]; then
        printf 'OS Optics 无法启动：%s\n可以尝试：%s\n' "$2" "$4" >&2
    else
        printf 'OS Optics could not start: %s\nWhat to try: %s\n' "$1" "$3" >&2
    fi
    exit 3
}

case "$(uname -s)" in
    Linux)
        # glibc 2.28 is the minimum: the numpy, scipy and OCP wheels and Node 24 need it.
        glibc=$(getconf GNU_LIBC_VERSION 2>/dev/null | sed -n 's/^glibc //p')
        [ -n "$glibc" ] || oso_die "this Linux system does not use glibc (glibc 2.28 or newer is required)." \
            "此 Linux 系统不使用 glibc（需要 glibc 2.28 或更新版本）。" \
            "use a glibc-based distribution such as RHEL/Rocky/Alma 8, Debian 10 or Ubuntu 20.04 or newer." \
            "请使用基于 glibc 的发行版，例如 RHEL/Rocky/Alma 8、Debian 10、Ubuntu 20.04 或更新版本。"
        major=${glibc%%.*}
        minor=${glibc#*.}
        minor=${minor%%.*}
        if [ "$major" -lt 2 ] || { [ "$major" -eq 2 ] && [ "$minor" -lt 28 ]; }; then
            oso_die "glibc $glibc is too old; OS Optics needs glibc 2.28 or newer." \
                "glibc $glibc 版本过旧；OS Optics 需要 glibc 2.28 或更新版本。" \
                "use a newer system, for example RHEL 8, Debian 10 or Ubuntu 20.04 or newer." \
                "请使用较新的系统，例如 RHEL 8、Debian 10、Ubuntu 20.04 或更新版本。"
        fi
        ;;
    Darwin)
        product=$(sw_vers -productVersion 2>/dev/null || echo 0)
        major=${product%%.*}
        minor=${product#*.}
        minor=${minor%%.*}
        [ "$minor" = "$product" ] && minor=0
        if [ "$major" -lt 13 ] || { [ "$major" -eq 13 ] && [ "$minor" -lt 5 ]; }; then
            oso_die "macOS $product is too old; OS Optics needs macOS 13.5 or newer." \
                "macOS $product 版本过旧；OS Optics 需要 macOS 13.5 或更新版本。" \
                "update macOS in System Settings, then start OS Optics again." \
                "请在“系统设置”中更新 macOS，然后重新启动 OS Optics。"
        fi
        # A downloaded folder carries the quarantine attribute, which makes Gatekeeper stop the bundled runtime's
        # binaries one by one. Opening this launcher is the user's consent to run the folder: clear it here, once.
        if xattr -p com.apple.quarantine "$OSO_ROOT/runtime/node/bin/node" >/dev/null 2>&1; then
            if [ "$oso_zh" = 1 ]; then
                printf -- '-> 正在清除 %s 的 macOS 下载隔离标记（仅首次启动）……\n' "$OSO_ROOT"
            else
                printf -- '-> Clearing the macOS download quarantine of %s (first start only)...\n' "$OSO_ROOT"
            fi >&2  # keep stdout clean for --headless --json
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
[ -x "$oso_python" ] || oso_die "the bundled Python is missing ($oso_python)." \
    "找不到内置的 Python（$oso_python）。" \
    "extract the whole OS Optics archive again into a new folder that you own." \
    "请把完整的 OS Optics 压缩包重新解压到一个属于你的新文件夹。"
exec "$oso_python" -I "$OSO_ROOT/app/launcher/oso_launcher.py" "$@"
