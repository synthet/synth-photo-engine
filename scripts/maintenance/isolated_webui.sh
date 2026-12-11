#!/usr/bin/env bash
# Isolated WebUI for live acceptance checks (af-1opom).
#
# Runs webui.py from an exported git ref in a one-off gpu-shell container, against the e2e
# Postgres (db-e2e / image_scoring_test) on port 7861, so a live check (for example: interrupt a
# run mid-scoring, restart, resume) touches neither the live library, the live WebUI nor this
# checkout. Every start goes through start_container(), which runs the guard
# (isolated_webui_guard.py) with the WebUI's own environment and exits before webui.py when it
# resolves to anything but the e2e database.
#
# Usage (from any checkout of this repo, Git Bash or Linux):
#   scripts/maintenance/isolated_webui.sh start <git-ref> [--cpu] [--remote-gpu]  export <ref> and start
#   scripts/maintenance/isolated_webui.sh kill                     SIGKILL (an interruption)
#   scripts/maintenance/isolated_webui.sh restart                  start again on the same ref
#   scripts/maintenance/isolated_webui.sh stop                     stop and remove the container
#   scripts/maintenance/isolated_webui.sh status
#
# --cpu hides the GPU (CUDA_VISIBLE_DEVICES=-1), e.g. to check the launcher while another job
# holds the GPU. The guard turns off gpu_runner in the container's config.json and environment.json copies, so scoring
# stays on this PC; --remote-gpu keeps the checkout's runner settings (other PCs' GPUs).
# Exports live in the gpu_shell_home volume under /root/isolated-webui/<sha>.
# Guide: docs/guides/ISOLATED_WEBUI.md
set -euo pipefail
export MSYS_NO_PATHCONV=1

NAME=image-scoring-isolated-webui
PORT=7861
BASE=/root/isolated-webui
HELPER=image-scoring-gpu-shell
# pwd -W gives Git Bash a Windows path, which native git.exe needs once MSYS path conversion is off.
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && { pwd -W 2>/dev/null || pwd; })"
TOP="$(git -C "$HERE" rev-parse --show-toplevel)"  # archive the whole tree, not this subfolder
# Compose needs the main checkout: its .env names the project and its volumes.
MAIN="$(dirname "$(git -C "$HERE" rev-parse --path-format=absolute --git-common-dir)")"
compose() { (cd "$MAIN" && docker compose --profile gpu-shell --profile e2e-inference "$@"); }

die() { echo "isolated-webui: $*" >&2; exit 1; }

ensure_db() {
  compose up -d db-e2e >/dev/null
  for _ in $(seq 1 30); do
    [[ "$(docker inspect -f '{{.State.Health.Status}}' image-scoring-postgres-e2e 2>/dev/null)" == healthy ]] && return 0
    sleep 2
  done
  die "db-e2e did not become healthy"
}

export_ref() {  # $1 = full sha; host git, so it works from any worktree
  local dir="$BASE/$1"
  docker exec "$HELPER" test -f "$dir/webui.py" 2>/dev/null && return 0
  docker exec "$HELPER" mkdir -p "$dir.tmp"
  git -C "$TOP" archive --format=tar "$1" | docker exec -i "$HELPER" tar -x -C "$dir.tmp"
  docker exec "$HELPER" sh -c "rm -rf '$dir' && mv '$dir.tmp' '$dir'"
}

start_container() {  # $1 = sha, $2 = cpu flag (0|1), $3 = remote-gpu flag (0|1)
  local sha="$1" cpu="$2" remote="$3" dir="$BASE/$1"
  docker exec -i "$HELPER" sh -c "cat > '$BASE/guard.py'" < "$HERE/isolated_webui_guard.py"
  local gpu_env=()
  [[ "$cpu" == 1 ]] && gpu_env=(-e CUDA_VISIBLE_DEVICES=-1)
  compose run -d --no-deps --name "$NAME" -p "$PORT:$PORT" -w "$dir" \
    --label "isolated-webui.sha=$sha" --label "isolated-webui.cpu=$cpu" \
    --label "isolated-webui.remote-gpu=$remote" -e ISOLATED_WEBUI_REMOTE_GPU="$remote" \
    -e POSTGRES_HOST=db-e2e -e POSTGRES_PORT=5432 -e POSTGRES_DB=image_scoring_test \
    -e PYTHONPATH="$dir" -e WEBUI_HOST=0.0.0.0 -e WEBUI_PORT="$PORT" \
    -e WEBUI_LOCK_FILE="$BASE/webui.lock" -e WEBUI_OPEN_UI=0 -e ENABLE_MCP_SERVER=0 \
    "${gpu_env[@]}" --entrypoint bash gpu-shell -c "
      set -e
      ln -sfn /app/models models
      for f in config.json environment.json; do [ -f /app/\$f ] && cp /app/\$f \$f || true; done
      python $BASE/guard.py
      exec python webui.py" >/dev/null
  for _ in $(seq 1 90); do
    if [[ "$(docker inspect -f '{{.State.Running}}' "$NAME" 2>/dev/null)" != true ]]; then
      docker logs --tail 20 "$NAME" >&2 || true
      die "container exited during startup (see logs above)"
    fi
    curl -sf "http://127.0.0.1:$PORT/api/health" >/dev/null && { echo "isolated-webui: up on :$PORT, ref $sha"; return 0; }
    sleep 2
  done
  die "no healthy WebUI on :$PORT after 180 s"
}

remove_container() { docker rm -f "$NAME" >/dev/null 2>&1 || true; }

case "${1:-}" in
  start)
    [[ -n "${2:-}" ]] || die "usage: start <git-ref> [--cpu] [--remote-gpu]"
    sha="$(git -C "$HERE" rev-parse --verify "$2^{commit}")" || die "unknown ref $2"
    cpu=0; remote=0
    for opt in "${@:3}"; do
      if [[ "$opt" == --cpu ]]; then cpu=1
      elif [[ "$opt" == --remote-gpu ]]; then remote=1
      else die "unknown option $opt"; fi
    done
    docker inspect "$NAME" >/dev/null 2>&1 && die "$NAME exists; run stop (or restart) first"
    ensure_db; export_ref "$sha"; start_container "$sha" "$cpu" "$remote" ;;
  restart)
    sha="$(docker inspect -f '{{index .Config.Labels "isolated-webui.sha"}}' "$NAME" 2>/dev/null)" || die "no $NAME container to restart"
    cpu="$(docker inspect -f '{{index .Config.Labels "isolated-webui.cpu"}}' "$NAME")"
    remote="$(docker inspect -f '{{index .Config.Labels "isolated-webui.remote-gpu"}}' "$NAME")"
    remove_container; ensure_db; start_container "$sha" "$cpu" "${remote:-0}" ;;
  kill) docker kill "$NAME" >/dev/null && echo "isolated-webui: killed (container kept for restart)" ;;
  stop) docker stop -t 30 "$NAME" >/dev/null 2>&1 || true; remove_container; echo "isolated-webui: stopped" ;;
  status)
    docker ps -a --filter "name=^$NAME\$" --format '{{.Names}} {{.Status}} sha={{.Label "isolated-webui.sha"}}'
    curl -sf "http://127.0.0.1:$PORT/api/health" && echo || echo "no WebUI on :$PORT" ;;
  *) sed -n '2,22p' "$0"; exit 2 ;;
esac
