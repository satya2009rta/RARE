#!/usr/bin/env bash
# Convert a HOA automaton to a DOT graph with positive-only transition labels.
#
# Runs autfilt -d, then strips negated ( ! ) conjuncts from edge labels so that
# e.g. "!back & !cfm & v.enter & !vote" becomes "v.enter".
# Transition acceptance marks (e.g. "\n{0}") are preserved and used to color
# edges (same palette as delta_to_env_hoa.py):
#
#   {0} unsafe        → red dashed
#   {1} co-live       → orange dotted
#   {2} dual-live     → blue (penwidth 2)
#   untagged          → default (black solid)
#
# Usage:
#   ./hoa_to_lts_dot.sh INPUT.hoa
#   # writes DOT to stdout
#
#   ./hoa_to_lts_dot.sh INPUT.hoa -o OUTPUT.dot
#   ./hoa_to_lts_dot.sh INPUT.hoa --output OUTPUT.dot
#
# Examples:
#   ./hoa_to_lts_dot.sh examples/voting/sys.hoa
#   ./hoa_to_lts_dot.sh examples/voting/sys.hoa | dot -Tpdf -o sys.pdf
#   ./hoa_to_lts_dot.sh examples/voting/sys.hoa -o /tmp/sys.dot
#   ./hoa_to_lts_dot.sh examples/voting/env_sys.hoa
#   # edge labels like "v.enter\n{0}", co-live/dual-live colored

set -euo pipefail

usage() {
  cat <<'EOF'
Usage: hoa_to_lts_dot.sh INPUT.hoa [-o OUTPUT.dot]

Convert a HOA file to DOT via autfilt -d, keeping only positive (non-!)
transition labels. Transition acceptance sets are kept and colored:
  {0}=unsafe (red dashed), {1}=co-live (orange dotted),
  {2}=dual-live (blue), untagged=default.

By default the DOT is written to stdout.

Options:
  -o, --output PATH   Write DOT to PATH instead of stdout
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
# Then color edges from env-style acceptance marks in the label.
emit() {
  autfilt "$INPUT" -d \
    | sed 's/[ ]*![A-Za-z_][A-Za-z0-9_.]* & //g' \
    | sed 's/[ ]*&[ ]*![A-Za-z_][A-Za-z0-9_.]*//g' \
    | sed 's/![A-Za-z_][A-Za-z0-9_.]*//g' \
    | sed 's/\[label="\([^"]*\\n{0}\)"\]/[label="\1", color="red", style="dashed"]/g' \
    | sed 's/\[label="\([^"]*\\n{1}\)"\]/[label="\1", color="orange", style="dotted"]/g' \
    | sed 's/\[label="\([^"]*\\n{2}\)"\]/[label="\1", color="blue", penwidth="2"]/g'
}

if [[ -n "$OUTPUT" ]]; then
  emit > "$OUTPUT"
  echo "Wrote $OUTPUT" >&2
else
  emit
fi
