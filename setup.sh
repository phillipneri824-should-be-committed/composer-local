#!/bin/sh
# Set up composer-local on macOS or Linux: pick a data folder, then run the setup wizard, which
# detects your GPU and RAM, recommends a model, and writes the MCP config and chat launcher.
#
#   ./setup.sh                      asks for everything
#   ./setup.sh --data-dir ~/music/composer
#   ./setup.sh --yes                accept all defaults
#   ./setup.sh --dry-run            show what would happen; write and install nothing
#   other options (--model, --models-dir, --no-env, --no-ollmcp, --no-pull) go to the wizard;
#   see: ./setup.sh --help
set -eu
repo=$(cd "$(dirname "$0")" && pwd)
data_dir=""
yes=""
dry=""
while [ $# -gt 0 ]; do
    case "$1" in
        --data-dir) data_dir="$2"; shift 2 ;;
        --yes|-y) yes="--yes"; shift ;;
        --dry-run) dry="--dry-run"; shift ;;
        --) shift; break ;;
        *) break ;;
    esac
done

if ! command -v uv >/dev/null 2>&1; then
    echo "composer-local needs uv (a Python package manager; it also installs Python for you)."
    echo "Install it, open a new terminal, and run this script again:"
    echo "  https://docs.astral.sh/uv/getting-started/installation/"
    exit 1
fi

case "$(uname -s)" in
    Darwin) default_home="$HOME/Library/Application Support/composer-local" ;;
    *) default_home="${XDG_DATA_HOME:-$HOME/.local/share}/composer-local" ;;
esac
default="${COMPOSER_LOCAL_HOME:-$default_home}"
if [ -z "$data_dir" ]; then
    if [ -n "$yes" ] || [ ! -t 0 ]; then
        data_dir="$default"
    else
        echo "Data folder for config, generated MIDI and caches. Pick a roomy disk if you also"
        echo "want Ollama models stored there (they are 3-65 GB each)."
        printf 'Data folder [%s] ' "$default"
        read -r answer
        data_dir="${answer:-$default}"
    fi
fi
case "$data_dir" in "~"*) data_dir="$HOME${data_dir#\~}" ;; esac
if [ -z "$dry" ]; then
    mkdir -p "$data_dir"
    data_dir=$(cd "$data_dir" && pwd)
fi
export COMPOSER_LOCAL_HOME="$data_dir"

# A custom data folder also holds uv's Python and package cache, unless you already chose places for them.
if [ -z "$dry" ] && [ "$data_dir" != "$default_home" ]; then
    export UV_CACHE_DIR="${UV_CACHE_DIR:-$data_dir/uv-cache}"
    export UV_PYTHON_INSTALL_DIR="${UV_PYTHON_INSTALL_DIR:-$data_dir/uv-python}"
fi

echo "Preparing Python and midikit (first run downloads about 100 MB)..."
exec uv run --directory "$repo/midikit" midikit-setup --home "$data_dir" $yes $dry "$@"
