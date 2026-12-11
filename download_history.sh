#!/usr/bin/env bash
# 用 unifi-protect-backup 的镜像运行 download_history.py，登录信息直接从正在运行的备份容器里取
# （只取 UFP_* 环境变量，写进一个 600 权限的临时文件，用完即删）。
# 片段下载到 config_history.toml 的 clips_dir。
# 用法：./download_history.sh --start 2025-03-24 --end 2025-12-31
#      ./download_history.sh --start x --end x --days 2025-05-01 2025-07-15
set -euo pipefail
cd "$(dirname "$0")"
CONFIG="${CONFIG:-config_history.toml}"
BACKUP_CONTAINER="${BACKUP_CONTAINER:-protect-backup}"   # 正在运行的 unifi-protect-backup 容器名
IMAGE="ghcr.io/ep1cman/unifi-protect-backup"
OUT="${OUT:-$(python3 common.py --config "$CONFIG" clips_dir)}"
mkdir -p "$OUT"

ENVF=$(mktemp); chmod 600 "$ENVF"; trap 'rm -f "$ENVF"' EXIT
docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$BACKUP_CONTAINER" | grep '^UFP_' > "$ENVF"

docker run --rm --name dengdeng-history-download --user "$(id -u):$(id -g)" \
    --env-file "$ENVF" -v "$OUT:/out" -v "$PWD:/app:ro" \
    --entrypoint python3 "$IMAGE" -u /app/download_history.py "$@"
