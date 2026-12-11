#!/usr/bin/env bash
# 每天凌晨跑一次：把所有还没出合集、且片段已下载完整的日期都处理掉（平时就是昨天；
# 备份积压或者某天没跑成，下次会自动补上），然后把新合集推送到 Mac 的照片 App。
# crontab -e 加一行（路径换成自己的）：
#   30 1 * * * $HOME/dengdeng-daily/run_daily.sh >> $HOME/logs/dengdeng_daily.log 2>&1
# 只处理指定某一天：./run_daily.sh 2026-10-15
set -euo pipefail
cd "$(dirname "$0")"
source .venv/bin/activate
export PYTHONUNBUFFERED=1   # 进度实时写进日志
export CONFIG="${CONFIG:-config.toml}"
WORK=$(python common.py --config "$CONFIG" work_dir)

process_days() {
    # 上一次还没跑完（比如补跑很多天）就跳过扫描，不会两个同时扫
    exec 9>"$WORK/run_daily.lock"
    if ! flock -n 9; then
        echo "$(date '+%F %T')  上一次扫描还在运行，跳过"
        return
    fi
    local DAYS
    if [ $# -gt 0 ]; then DAYS="$*"; else DAYS="$(python pending_days.py --config "$CONFIG")"; fi
    [ -z "$DAYS" ] && { echo "$(date '+%F %T')  没有待处理的日期"; return; }

    for DAY in $DAYS; do
        echo "===== $(date '+%F %T')  处理 $DAY ====="
        # 最低 CPU/IO 优先级，不影响同一台机器上的其他服务；某一天出错不影响后面的日期
        nice -n 19 ionice -c 3 python scan.py --config "$CONFIG" --day "$DAY" || { echo "  $DAY 扫描失败"; continue; }
        nice -n 19 ionice -c 3 python highlight.py --config "$CONFIG" --day "$DAY" || echo "  $DAY 剪辑失败"
    done
    exec 9>&-
}

process_days "$@"
./push_to_photos.sh || echo "  推送到照片失败"
echo "===== $(date '+%F %T')  全部完成 ====="
