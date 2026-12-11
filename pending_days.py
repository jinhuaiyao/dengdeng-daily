"""列出还没生成合集、且片段已经下载完整的日期（每行一个），给 run_daily.sh 用。

"下载完整"的判断：日期早于今天，并且
  - 已经有更晚日期的片段（unifi-protect-backup 按时间顺序下载，后面的日期有了说明这天下完了），或者
  - 这天最新的片段文件已经 quiet_minutes 分钟没有变化。
没有识别到等等的日期也会记进 dailies（output 为空），不会每天重复扫。
"""
import argparse
import datetime as dt
import re
import time

from common import load_config, open_db

DAY_RE = re.compile(r"^\d{4}/\d{2}/\d{2}$")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--quiet-minutes", type=float, default=60)
    ap.add_argument("--require-marker", help="只有当天目录里有这个标记文件才算下载完整（download_history.py 写 .complete）")
    args = ap.parse_args()
    cfg = load_config(args.config)
    db = open_db(cfg)

    root = cfg["clips_dir"]
    days = {}
    for d in root.glob("*/*/*"):
        rel = d.relative_to(root).as_posix()
        if d.is_dir() and DAY_RE.match(rel):
            mtimes = [p.stat().st_mtime for p in d.rglob("*.mp4")]
            if mtimes:
                days[rel.replace("/", "-")] = max(mtimes)

    done = {r[0] for r in db.execute("SELECT day FROM dailies")}
    today = dt.date.today().isoformat()
    ordered = sorted(days)
    for i, day in enumerate(ordered):
        if day >= today or day in done:
            continue
        if args.require_marker:
            if (root / day.replace("-", "/") / args.require_marker).exists():
                print(day)
            continue
        has_later = i + 1 < len(ordered)
        quiet = time.time() - days[day] > args.quiet_minutes * 60
        if has_later or quiet:
            print(day)


if __name__ == "__main__":
    main()
