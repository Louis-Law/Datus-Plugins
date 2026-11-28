#!/usr/bin/env bash

set -u
set -o pipefail

usage() {
    cat <<'EOF'
Usage: ./pack-all-plugins.sh [--with-deps] [--plugin DISTRIBUTION] [--output-dir DIR] [--source-root DIR]

Pack Datus plugins into dist/<distribution>/<version>/ using datus plugin pack.

Options:
  --with-deps  Include all dependency wheels for offline installation.
  --plugin     Pack only the named distribution (default: every plugin).
  --output-dir Override the dist directory.
  --source-root Pack a different checkout (for example an immutable release tag).
  -h, --help   Show this help message.
EOF
}

with_deps=false
selected_plugin=""
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
output_dir=""
while (( $# > 0 )); do
    case "$1" in
        --with-deps) with_deps=true; shift ;;
        --plugin|--output-dir|--source-root)
            if (( $# < 2 )) || [[ -z "$2" ]]; then
                usage >&2
                exit 2
            fi
            case "$1" in
                --plugin) selected_plugin="$2" ;;
                --output-dir) output_dir="$2" ;;
                --source-root) repo_root="$2" ;;
            esac
            shift 2
            ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
done

if ! command -v datus >/dev/null 2>&1; then
    echo "Error: datus is not installed or is not in PATH." >&2
    exit 127
fi

repo_root="$(cd "$repo_root" && pwd)" || exit 1
output_dir="${output_dir:-${repo_root}/dist}"
mkdir -p "$output_dir"
output_dir="$(cd "$output_dir" && pwd)" || exit 1

plugin_dirs=()
while IFS= read -r -d '' pyproject; do
    if grep -Fq '[project.entry-points."datus.plugins"]' "$pyproject"; then
        if [[ -n "$selected_plugin" ]]; then
            name=$(python3 -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1], "rb"))["project"]["name"])' "$pyproject") || exit 1
            [[ "$name" == "$selected_plugin" ]] || continue
        fi
        plugin_dirs+=("$(dirname "$pyproject")")
    fi
done < <(
    find "$repo_root" \
        \( -path "$repo_root/.git" \
        -o -path "$repo_root/.codex" \
        -o -path "$repo_root/.datus-e2e" \
        -o -path "$repo_root/.venv" \
        -o -path "$repo_root/plugin-build" \
        -o -path "$output_dir" \
        -o -name build \
        -o -name dist \) -prune \
        -o -name pyproject.toml -type f -print0
)

if (( ${#plugin_dirs[@]} == 0 )); then
    echo "Error: no matching Datus plugin projects found under $repo_root." >&2
    exit 1
fi

failed=()
for plugin_dir in "${plugin_dirs[@]}"; do
    relative_dir="${plugin_dir#"$repo_root"/}"
    metadata=$(python3 -c 'import sys,tomllib; p=tomllib.load(open(sys.argv[1], "rb"))["project"]; print(p["name"] + "/" + p["version"])' "$plugin_dir/pyproject.toml") || exit 1
    if [[ ! "$metadata" =~ ^datus-[a-z0-9-]+/[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
        echo "Error: unsafe distribution/version: $metadata" >&2
        exit 1
    fi
    plugin_output="$output_dir/$metadata"
    mkdir -p "$plugin_output"
    echo "==> Packing ${relative_dir}"
    if [[ "$with_deps" == true ]]; then
        datus plugin pack "$plugin_dir" -o "$plugin_output" --with-deps
    else
        datus plugin pack "$plugin_dir" -o "$plugin_output"
    fi
    if (( $? != 0 )); then
        failed+=("$relative_dir")
    fi
done

echo
if (( ${#failed[@]} > 0 )); then
    echo "Failed to pack ${#failed[@]} of ${#plugin_dirs[@]} plugin(s):" >&2
    printf '  - %s\n' "${failed[@]}" >&2
    exit 1
fi

echo "Packed ${#plugin_dirs[@]} plugin(s) into $output_dir"
