#!/usr/bin/env bash
# Convert a HOA automaton to a DOT graph with positive-only transition labels.
#
# Runs autfilt -d, then strips negated ( ! ) conjuncts from edge labels so that
# e.g. "!back & !cfm & v.enter & !vote" becomes "v.enter".
# Transition acceptance marks (e.g. "\n{0}") are preserved.
#
# Usage:
#   ./hoa_to_lts_dot.sh INPUT.hoa
#   # writes INPUT.dot (same directory)
#
#   ./hoa_to_lts_dot.sh INPUT.hoa -o OUTPUT.dot
#   ./hoa_to_lts_dot.sh INPUT.hoa --output OUTPUT.dot
#
# Examples:
#   ./hoa_to_lts_dot.sh examples/voting/sys.hoa
#   # writes examples/voting/sys.dot
#
#   ./hoa_to_lts_dot.sh examples/voting/sys.hoa -o /tmp/sys.dot
#   ./hoa_to_lts_dot.sh examples/voting/env_sys.hoa
#   # edge labels like "v.enter\n{0}"

set -euo pipefail

usage() {
  cat <<'EOF'
Usage: hoa_to_lts_dot.sh INPUT.hoa [-o OUTPUT.dot]

Convert a HOA file to DOT via autfilt -d, keeping only positive (non-!)
transition labels. Transition acceptance sets (e.g. {0}) are kept.

Options:
  -o, --output PATH   Write DOT to PATH (default: INPUT with .hoa -> .dot)
  -h, --help          Show this help
EOF
}

INPUT=""
OUTPUT=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    -o|--output)
      if [[ $# -lt 2 ]]; then
        echo "error: $1 requires a path argument" >&2
        exit 1
      fi
      OUTPUT="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    -*)
      echo "error: unknown option: $1" >&2
      usage >&2
      exit 1
      ;;
    *)
      if [[ -n "$INPUT" ]]; then
        echo "error: unexpected argument: $1" >&2
        usage >&2
        exit 1
      fi
      INPUT="$1"
      shift
      ;;
  esac
done

if [[ -z "$INPUT" ]]; then
  echo "error: INPUT.hoa is required" >&2
  usage >&2
  exit 1
fi

if [[ ! -f "$INPUT" ]]; then
  echo "error: file not found: $INPUT" >&2
  exit 1
fi

if [[ "$INPUT" != *.hoa ]]; then
  echo "error: input must end in .hoa: $INPUT" >&2
  exit 1
fi

if [[ -z "$OUTPUT" ]]; then
  OUTPUT="${INPUT%.hoa}.dot"
fi

if ! command -v autfilt >/dev/null 2>&1; then
  echo "error: 'autfilt' not found on PATH. Install Spot and add it to PATH." >&2
  exit 1
fi

if ! autfilt --version >/dev/null 2>&1; then
  echo "error: 'autfilt' is not usable. Install Spot and add it to PATH." >&2
  exit 1
fi

# Strip negated AP conjuncts only (AP names: letter/underscore + alnum/._).
# Do not use [^ ]* / [^ "]* — those also consume trailing "\n{0}" acceptance marks.
autfilt "$INPUT" -d \
  | sed 's/[ ]*![A-Za-z_][A-Za-z0-9_.]* & //g' \
  | sed 's/[ ]*&[ ]*![A-Za-z_][A-Za-z0-9_.]*//g' \
  | sed 's/![A-Za-z_][A-Za-z0-9_.]*//g' \
  > "$OUTPUT"

echo "Wrote $OUTPUT"
