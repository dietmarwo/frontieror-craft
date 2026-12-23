#!/usr/bin/env bash
# Run with a fresh virtual environment's interpreter.
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
python_bin=${PYTHON:-python}

if [[ ${1:-} == base ]]; then
  "$python_bin" -B "$root/tests/auto_craft.py"
  "$python_bin" -B "$root/tests/capability_checks.py"
  "$python_bin" -B "$root/tests/auto_workflow.py"
  exit
fi

case "${1:-}" in
  # P rows: the historical pins with the HiGHS of the competition image.
  P37) pins=requirements-craft.txt; highs=1.15.1 ;;
  P38) pins=requirements-craft-h38.txt; highs=1.15.1 ;;
  P39) pins=requirements-craft-h39.txt; highs=1.15.1 ;;
  H37) pins=requirements-craft.txt; highs=1.16.1 ;;
  H38) pins=requirements-craft-h38.txt; highs=1.16.1 ;;
  H39) pins=requirements-craft-h39.txt; highs=1.16.1 ;;
  # P39B and H39B: the pins that were current from 17 to 19 December.
  P39B) pins=requirements-craft-h39b.txt; highs=1.15.1 ;;
  H39B) pins=requirements-craft-h39b.txt; highs=1.16.1 ;;
  # P41 and H41: the pins that were current from 19 to 20 December, which remain the fallback.
  P41) pins=requirements-craft-h41.txt; highs=1.15.1 ;;
  H41) pins=requirements-craft-h41.txt; highs=1.16.1 ;;
  # C15 and C16: the current pins, installed on the competition portal on 22 December with HiGHS 1.15.1.
  C15) pins=requirements-craft-current.txt; highs=1.15.1 ;;
  C16) pins=requirements-craft-current.txt; highs=1.16.1 ;;
  *) echo "Usage: $0 {base|P37|P38|P39|P39B|P41|H37|H38|H39|H39B|H41|C15|C16}" >&2; exit 2 ;;
esac
export CRAFT_REQUIREMENTS="$root/tests/$pins"
schedule_pin=$(sed -n 's/^scheduling-craft==//p' "$CRAFT_REQUIREMENTS")
"$python_bin" -m pip install --only-binary=:all: -r "$CRAFT_REQUIREMENTS" \
  "scheduling-craft[cp,mip]==$schedule_pin" "highspy==$highs" "ortools==9.15.6755"
"$python_bin" -m pip check
"$python_bin" -m pip freeze --all
run_dir=$(mktemp -d)
trap 'rm -rf "$run_dir"' EXIT
cd "$run_dir"
"$python_bin" -c 'import highspy, lp_ip_craft, ortools, scheduling_craft, vrp_craft; print(*(m.__file__ for m in (highspy, lp_ip_craft, ortools, scheduling_craft, vrp_craft)), sep="\n")'
for suite in auto_craft auto_portfolio auto_requests auto_scheduling_guides auto_wheels auto_native_replay selection_rules; do
  "$python_bin" -B "$root/tests/$suite.py"
done
# The catalogue names only the current pins.
case "$1" in C15|C16) "$python_bin" -B "$root/tests/auto_catalogue.py" ;; esac
