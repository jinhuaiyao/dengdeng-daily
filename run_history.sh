#!/usr/bin/env bash
# 历史录像的全量处理：download_history.py 下完一天，这里就扫描 + 剪合集 + 推送到照片。
# 同时跑 PARALLEL 个日期；下载还在进行时会一直等新的日期，下载结束且没有待处理日期时退出。
# 可以随时中断重跑：扫过的片段、出过合集的日期、推送过的视频都会跳过。
# 用法：nohup ./run_history.sh >> ~/logs/dengdeng_history.log 2>&1 &
set -uo pipefail
cd "$(dirname "$0")"
source .venv/bin/activate
export PYTHONUNBUFFERED=1
export CONFIG="${CONFIG:-config_history.toml}"
PARALLEL="${PARALLEL:-2}"
export WORK=$(python common.py --config "$CONFIG" work_dir)

exec 9>"$WORK/run_history.lock"
flock -n 9 || { echo "$(date '+%F %T')  已经在运行，退出"; exit 0; }

process_day() {
    local DAY=$1
    echo "$(date '+%F %T')  开始 $DAY"
    nice -n 19 ionice -c 3 python scan.py --config "$CONFIG" --day "$DAY" > "$WORK/scan_$DAY.log" 2>&1 \
        || { echo "$(date '+%F %T')  $DAY 扫描失败，见 $WORK/scan_$DAY.log"; return; }
    nice -n 19 ionice -c 3 python highlight.py --config "$CONFIG" --day "$DAY" 2>&1 | grep -E "选中|没有识别|合集已生成|失败" | sed "s/^/  /"
    ./push_to_photos.sh | grep -v '^1$'   # 另一个进程正在推送时会跳过，下一天推送时补上
}
export -f process_day

while true; do
    DAYS=$(python pending_days.py --config "$CONFIG" --require-marker .complete)
    if [ -z "$DAYS" ]; then
        if docker ps -q --filter name=dengdeng-history-download | grep -q .; then
            sleep 300; continue      # 下载还在进行，等新的日期
        fi
        break
    fi
    echo "$DAYS" | xargs -P "$PARALLEL" -I{} bash -c 'process_day {}'
done
./push_to_photos.sh || true
echo "$(date '+%F %T')  全部完成"
