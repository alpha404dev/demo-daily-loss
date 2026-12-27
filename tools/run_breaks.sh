#!/bin/sh
# Every break, several groups at the same time (each has its own database and copy). usage: tools/run_breaks.sh OUTDIR
# The EP04 group runs last, alone: its drills are timed.
cd "$(dirname "$0")/.." || exit 1
rm -f "$1"/g?.txt
n=0
for rows in "R1 永" "R2" "R3 R4 R5 R6 R7 R8 R9 引 紅" "M1 M2 M3 M4 M5 M6 M7" "M8 M9 故" "B1 絕" "B2 B3 B4 B5 B6 B7 B8 B9"; do
  n=$((n + 1))
  uv run python tools/break_it.py $rows > "$1/g$n.txt" 2>&1 &
done
wait
uv run python tools/break_it.py K 08 未 通 只 > "$1/g8.txt" 2>&1
cat "$1"/g?.txt | grep -E '^\|.*(caught|MISSED) \|$'
grep -hE '^[0-9]+ breaks|Error' "$1"/g?.txt
