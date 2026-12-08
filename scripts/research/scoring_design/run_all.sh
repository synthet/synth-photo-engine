#!/bin/bash
# T-5 runs. Each run waits until the GPU and the VM are idle.
cd /app
export PYTHONPATH=/app PYTHONIOENCODING=utf-8
L=.agent/scratch/scoring_design
R=$L/runs
mkdir -p $R
gate() {
  ok=0
  for i in $(seq 1 600); do
    g=$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits | head -1)
    a=$(awk '/MemAvailable/ {print $2}' /proc/meminfo)
    if [ "$g" -lt 700 ] && [ "$a" -gt 9500000 ]; then ok=$((ok+1)); else ok=0; fi
    if [ "$ok" -ge "$1" ]; then echo "$(date -u +%FT%TZ) gate ok gpu=$g avail_kb=$a checks=$i" >> $L/run.log; return 0; fi
    sleep 30
  done
  echo "$(date -u +%FT%TZ) gate timeout" >> $L/run.log; return 1
}
run() {
  gate $GATE || return
  GATE=2
  echo "$(date -u +%FT%TZ) start $*" >> $L/run.log
  timeout 1800 python scripts/research/scoring_design/design_bench.py "$@" --out $R > $L/last.out 2>&1
  rc=$?
  echo "$(date -u +%FT%TZ) end $* rc=$rc" >> $L/run.log
  sleep 10
}
GATE=20
for r in 1 2 3; do
  run --design image --name image-r$r
  run --design micro --k 8 --name micro8-r$r
  run --design micro --k 32 --name micro32-r$r
  run --design model --name model-r$r
  run --design model-unload --name model-unload-r$r
done
for d in "image" "micro --k 8" "model" "model-unload"; do
  n=$(echo $d | sed 's/micro --k 8/micro8/')
  run --design $d --name $n-kill --kill-after 500
  cp $R/$n-kill.ledger.jsonl $R/$n-kill.ledger.jsonl.atkill
  run --design $d --name $n-resume --ledger $n-kill --resume
done
run --phases --name phases-resident
run --phases --release --name phases-release
run --overlap --name overlap
echo DONE >> $L/run.log
