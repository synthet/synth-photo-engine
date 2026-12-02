#!/bin/sh
# Memory sampler for one process inside a container (af-7qnf6). One TSV line per second.
#
#   sh sampler.sh <out.tsv> [process-regex]
#
# Default process: the WebUI (python ... webui.py). Columns are in kB except gpu_mb.
# pss_kb is proportional set size (shared pages split between the processes mapping them).
# Timestamps are UTC ISO. The file is appended line by line, so an OOM kill of the
# sampled process (or of the sampler) loses nothing already written.
OUT=${1:?usage: sampler.sh <out.tsv> [process-regex]}
PAT=${2:-webui\.py}
mkdir -p "$(dirname "$OUT")"
[ -f "$OUT" ] || printf 'ts\tpid\trss_kb\thwm_kb\tanon_kb\tfile_kb\tshmem_kb\tpss_kb\tvm_avail_kb\ttf_libs\tgpu_mb\n' > "$OUT"
while :; do
  PID=$(ps -eo pid,args | awk -v pat="$PAT" '$0 ~ /python/ && $0 ~ pat && $0 !~ /awk|sampler\.sh/ {print $1; exit}')
  AV=$(awk '/^MemAvailable/ {print $2}' /proc/meminfo)
  RSS=; HWM=; AN=; FI=; SH=; PSS=; TF=
  if [ -n "$PID" ] && [ -r "/proc/$PID/status" ]; then
    RSS=$(awk '/^VmRSS/ {print $2}' "/proc/$PID/status")
    HWM=$(awk '/^VmHWM/ {print $2}' "/proc/$PID/status")
    AN=$(awk '/^RssAnon/ {print $2}' "/proc/$PID/status")
    FI=$(awk '/^RssFile/ {print $2}' "/proc/$PID/status")
    SH=$(awk '/^RssShmem/ {print $2}' "/proc/$PID/status")
    PSS=$(awk '/^Pss:/ {print $2}' "/proc/$PID/smaps_rollup" 2>/dev/null)
    TF=$(grep -c 'libtensorflow' "/proc/$PID/maps" 2>/dev/null)
  fi
  G=$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits 2>/dev/null | head -1)
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$(date -u +%Y-%m-%dT%H:%M:%S)" "$PID" "$RSS" "$HWM" "$AN" "$FI" "$SH" "$PSS" "$AV" "$TF" "$G" >> "$OUT"
  sleep 1
done
