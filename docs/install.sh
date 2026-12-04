#!/bin/sh
# Install mixtape, a Python framework for GStreamer pipelines: https://shashi.to/mixtape/
#
#   curl --proto '=https' --tlsv1.2 -LsSf https://shashi.to/mixtape/install.sh | sh
#
# Read it first with `curl --proto '=https' --tlsv1.2 -LsSf https://shashi.to/mixtape/install.sh | less`.
# Each GitHub release attaches this script with its provenance: `gh attestation verify install.sh
# --repo ashwoods/mixtape --signer-workflow ashwoods/mixtape/.github/workflows/release.yml` checks
# a copy came from the release workflow of ashwoods/mixtape.
#
# What it does:
#   1. Installs uv (https://docs.astral.sh/uv/) with astral's installer, only when `uv` is not
#      on PATH. An uv you have is never touched.
#   2. Installs mixtape as a uv tool: its own environment, with `mixtape` on your PATH.
#      macOS: GStreamer comes from PyPI wheels (mixtape's `gst` extra), about 1 GB.
#      Linux: GStreamer and PyGObject come from apt; when missing, it prints the apt command
#      and exits 1, having installed nothing.
#   3. Runs mixtape once, so GStreamer builds its plugin registry (minutes the first time).
# It never runs sudo and never asks a question.
#
# Environment variables:
#   MIXTAPE_VERSION         the version to install (default: the release this script comes
#                           with; the newest on PyPI in a checkout). Running the script again
#                           installs it again, which is how mixtape is upgraded.
#   MIXTAPE_EXTRAS          the extras to install, comma separated (default: http); "" for none.
#   MIXTAPE_NO_MODIFY_PATH  set it to leave your shell's startup files alone (no
#                           `uv tool update-shell`; astral's installer gets UV_NO_MODIFY_PATH=1).
set -eu

# Everything runs from `main`, called on the last line: a truncated download runs nothing.
main() {
    version="${MIXTAPE_VERSION:-latest}" # a release stamps its version here (release.yml)
    extras="${MIXTAPE_EXTRAS-http}"
    case "$(uname -s)" in
        Darwin)
            python=3.12 # what the GStreamer wheels have for macOS
            extras="gst${extras:+,$extras}"
            ;;
        Linux)
            python=/usr/bin/python3
            check_system_python "$python"
            ;;
        *) die "mixtape installs on macOS and Linux, not on $(uname -s)." ;;
    esac
    ensure_uv

    spec="mixtape${extras:+[$extras]}"
    if [ "$version" = latest ]; then
        set -- --upgrade "$spec"
    else
        set -- "$spec==$version"
    fi
    uv tool install --python "$python" "$@"
    bin="$(uv tool dir --bin)"
    if [ "$(uname -s)" = Linux ]; then
        # uv's tool environments cannot see the system's packages yet (astral-sh/uv#18303): set
        # what `--system-site-packages` would. uv keeps it on `uv tool upgrade` and reinstalls.
        cfg="$(uv tool dir)/mixtape/pyvenv.cfg"
        sed 's/^include-system-site-packages = false$/include-system-site-packages = true/' \
            "$cfg" >"$cfg.new"
        mv "$cfg.new" "$cfg"
        grep -qx 'include-system-site-packages = true' "$cfg" || die "Could not edit $cfg"
    fi
    warm_up "$bin"
    path_note="Add $bin to your PATH to run it."
    if [ -z "${MIXTAPE_NO_MODIFY_PATH:-}" ] && uv tool update-shell --quiet; then
        path_note="Open a new terminal to have it on your PATH."
    fi

    say ""
    say "mixtape is installed. $path_note"
    say ""
    say "Try it:         mixtape run \"videotestsrc num-buffers=60 ! fakesink\" && echo done"
    vars="" # the variables this run had, for the same install again
    [ -z "${MIXTAPE_EXTRAS+set}" ] || vars="$vars MIXTAPE_EXTRAS='$MIXTAPE_EXTRAS'"
    [ -z "${MIXTAPE_NO_MODIFY_PATH:-}" ] || vars="$vars MIXTAPE_NO_MODIFY_PATH=1"
    say "Upgrade it:     curl --proto '=https' --tlsv1.2 -LsSf https://shashi.to/mixtape/install.sh |${vars:+ env$vars} sh"
    say "Uninstall it:   uv tool uninstall mixtape"
}

say() { printf '%s\n' "$*"; }
die() { # LINE...: the first line is the error
    printf 'error: %s\n' "$1" >&2
    shift
    [ $# -eq 0 ] || printf '%s\n' "$@" >&2
    exit 1
}

has_gst() {
    "$1" -c 'import gi; gi.require_version("Gst", "1.0"); from gi.repository import Gst' \
        >/dev/null 2>&1
}

# Linux: mixtape runs on the distribution's Python, which has GStreamer and PyGObject from apt.
check_system_python() { # PYTHON
    if [ -x "$1" ] && ! "$1" -c 'import sys; sys.exit(sys.version_info < (3, 12))'; then
        die "mixtape needs Python 3.12 or newer, and $1 is $("$1" -V 2>&1)." \
            "Use Ubuntu 24.04 or newer, or Debian 13 or newer."
    fi
    has_gst "$1" && return
    if ! command -v apt-get >/dev/null 2>&1; then
        die "mixtape needs GStreamer and PyGObject (Python's gi) from your distribution," \
            "for $1 (3.12 or newer). See https://shashi.to/mixtape/ for the packages."
    fi
    apt="apt install"
    [ "$(id -u)" -eq 0 ] || apt="sudo apt install"
    die "mixtape needs GStreamer and PyGObject (Python's gi) from apt. Run:" "" \
        "  $apt python3-gi python3-gst-1.0 python3-venv gstreamer1.0-tools \\" \
        "    gstreamer1.0-plugins-base gstreamer1.0-plugins-good" "" \
        "then this installer again (Ubuntu 24.04 or newer, Debian 13 or newer)."
}

ensure_uv() {
    command -v uv >/dev/null 2>&1 && return
    say "Installing uv (https://astral.sh/uv/install.sh)"
    [ -z "${MIXTAPE_NO_MODIFY_PATH:-}" ] || export UV_NO_MODIFY_PATH=1
    # Downloaded first, so that a failed download fails here rather than run half a script.
    uv_sh="$(mktemp "${TMPDIR:-/tmp}/uv-install.XXXXXX")"
    curl --proto '=https' --tlsv1.2 -LsSf -o "$uv_sh" https://astral.sh/uv/install.sh ||
        die "Could not download uv's installer from https://astral.sh/uv/install.sh."
    env UV_PRINT_QUIET=1 sh "$uv_sh"
    rm -f "$uv_sh"
    # Where astral's installer puts uv, which this shell's PATH does not have yet.
    for dir in "$HOME/.local/bin" "${XDG_DATA_HOME:+$XDG_DATA_HOME/../bin}" \
        "${XDG_BIN_HOME:-}" "${UV_INSTALL_DIR:-}"; do
        [ -z "$dir" ] || PATH="$dir:$PATH"
    done
    command -v uv >/dev/null 2>&1 || die "uv was installed but is not on PATH."
}

# Runs mixtape once. GStreamer builds its plugin registry on the first start: 20 s to 4 min on
# macOS. The output goes to a log, which is shown only when this fails.
warm_up() { # BIN
    log="$(mktemp "${TMPDIR:-/tmp}/mixtape-install.XXXXXX")"
    say "Preparing GStreamer; the first time takes a few minutes (its output: $log)..."
    if "$1/mixtape" run "videotestsrc num-buffers=60 ! fakesink" >"$log" 2>&1; then
        rm -f "$log"
        return
    fi
    # A release without the `gst` extra has no GStreamer on macOS.
    if [ "$(uname -s)" = Darwin ] &&
        ! "$(uv tool dir)/mixtape/bin/python" -c 'import gi' 2>/dev/null; then
        uv tool uninstall mixtape || true
        rm -f "$log"
        die "This mixtape release has no GStreamer for macOS yet, so it is removed again." \
            "Install GStreamer with Homebrew instead: https://shashi.to/mixtape/"
    fi
    tail -n 20 "$log" >&2
    die "mixtape does not start. The whole output is in $log"
}

main "$@"
