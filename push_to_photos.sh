#!/usr/bin/env bash
# 把 archive 里还没推送过的合集导入 Mac 的"照片"App，iCloud 照片会同步到 iPhone。
# Mac 的地址、相簿名在配置文件的 [photos_push] 里；host 留空就什么都不做。
# 推送成功后在当天的 archive 目录里留一个 .pushed_to_photos 标记，不会重复导入；
# Mac 睡眠或关机时推送失败，下次运行会自动重试。
# 用法：./push_to_photos.sh                         推送所有没推送过的
#      ./push_to_photos.sh 2026-10-11              只推送某一天
#      CONFIG=config_history.toml ./push_to_photos.sh   推送历史年份的
set -uo pipefail
cd "$(dirname "$0")"
[ -f .venv/bin/activate ] && source .venv/bin/activate
CONFIG="${CONFIG:-config.toml}"
conf() { python common.py --config "$CONFIG" "$1"; }

MAC=$(conf photos_push.host)
[ -z "$MAC" ] && exit 0
ALBUM=$(conf photos_push.album);  ALBUM="${ALBUM:-$(conf name)每日合集}"
INBOX=$(conf photos_push.inbox);  INBOX="${INBOX:-dengdeng-inbox}"   # Mac 上 ~ 下的中转目录
NAME=$(conf name)
ARCHIVE="${ARCHIVE:-$(conf archive_dir)}"
WORK=$(conf work_dir)
SSH=(ssh -n -o BatchMode=yes -o ConnectTimeout=10 "$MAC")

exec 8>"$WORK/push_to_photos.lock"
flock -n 8 || { echo "$(date '+%F %T')  推送已经在运行，跳过"; exit 0; }

if [ $# -gt 0 ]; then
    FILES=()
    for d in "$@"; do FILES+=("$ARCHIVE/${d:0:4}/${d:5:2}/${d:8:2}/${NAME}_$d.mp4"); done
else
    mapfile -t FILES < <(find "$ARCHIVE" -name "${NAME}_*.mp4" | sort)
fi

if ! "${SSH[@]}" "mkdir -p ~/$INBOX" 2>/dev/null; then
    echo "$(date '+%F %T')  连不上 $MAC（睡眠或关机？），下次再推送"
    exit 0
fi
scp -q import_photos.applescript "$MAC:$INBOX/import_photos.applescript" || exit 1

TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
for f in "${FILES[@]}"; do
    [ -f "$f" ] || { echo "  没有这个文件: $f"; continue; }
    dir=$(dirname "$f"); name=$(basename "$f")
    [ -e "$dir/.pushed_to_photos" ] && continue
    day=${name#"${NAME}_"}; day=${day%.mp4}
    # 写入拍摄时间（当天 21:00 北京时间），这样在 iPhone 时间线上排在那一天
    ffmpeg -v error -y -i "$f" -map 0 -c copy -metadata creation_time="${day}T13:00:00Z" \
        -movflags +faststart "$TMP/$name" || { echo "  $day 写入日期失败"; continue; }
    if scp -q "$TMP/$name" "$MAC:$INBOX/$name" \
        && "${SSH[@]}" "osascript ~/$INBOX/import_photos.applescript '$ALBUM' \"\$HOME/$INBOX/$name\" && rm -f \"\$HOME/$INBOX/$name\""; then
        date '+%F %T' > "$dir/.pushed_to_photos"
        echo "  $day 已导入照片「$ALBUM」"
    else
        echo "  $day 导入失败，下次重试"
    fi
    rm -f "$TMP/$name"
done
