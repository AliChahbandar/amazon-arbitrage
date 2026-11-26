#!/usr/bin/env bash
# Optional daily job. OFF by default: nothing calls this until you add it to cron (see README).
# It only reads data and writes reports. It never buys, lists or emails anything.
#
# 1. Imports every price list in pricelists/ whose file name matches a mapping in config/mappings/
#    (pricelists/acme.csv uses config/mappings/acme.yaml and the supplier name inside it).
# 2. Runs the deal finder.
# 3. Writes deals.csv, categories.csv and summary.md to data/reports/.
set -uo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$DIR"
LOG="$DIR/data/daily_run.log"
mkdir -p "$DIR/data"
{
  echo "=== $(date '+%Y-%m-%d %H:%M:%S') daily run ==="
  shopt -s nullglob
  for file in pricelists/*.csv pricelists/*.xlsx; do
    name="$(basename "${file%.*}")"
    if [ -f "config/mappings/$name.yaml" ]; then
      ./run import-distributor "$file" --mapping "$name" || echo "import failed: $file (continuing)"
    else
      echo "skipped $file: no config/mappings/$name.yaml"
    fi
  done
  ./run run || echo "run failed"
  ./run report || echo "report failed"
} >> "$LOG" 2>&1
