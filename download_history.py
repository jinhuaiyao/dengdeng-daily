"""一次性下载 Protect 里的历史 person 片段（比如 2025 年），给 scan.py / highlight.py 用。

在 unifi-protect-backup 的镜像里运行（里面有 uiprotect 库），登录信息用和备份容器一样的环境变量：
    docker run --rm --env-file ufp.env -v <输出目录>:/out -v <本目录>:/app:ro \
        --entrypoint python3 ghcr.io/ep1cman/unifi-protect-backup /app/download_history.py \
        --start 2025-03-24 --end 2025-12-31

和 unifi-protect-backup 的区别：
  - 只下指定日期范围，不会一路下到今天
  - 同一摄像头重叠/相邻（间隔 < merge_gap 秒）的事件合并成一个片段，避免重复下同一段画面；
    合并后太长的按 max_len 秒切开
  - 文件结构和现在的备份一样：YYYY/MM/DD/<摄像头>/HH-MM-SS_Ns.mp4（本地时间）
  - 可以随时中断重跑：已下载的文件跳过；一天下完会在当天目录留 .complete 标记
"""
import argparse
import asyncio
import datetime as dt
import os
import time
from pathlib import Path

from uiprotect import ProtectApiClient
from uiprotect.data import EventType, SmartDetectObjectType

TZ = dt.timezone(dt.timedelta(hours=8))


def merge_events(events, gap, max_len):
    by_cam = {}
    for e in events:
        if e.end is None:
            continue
        by_cam.setdefault(e.camera_id, []).append((e.start, e.end))
    windows = []
    for cam, spans in by_cam.items():
        spans.sort()
        cur_s, cur_e = spans[0]
        for s, e in spans[1:]:
            if (s - cur_e).total_seconds() <= gap:
                cur_e = max(cur_e, e)
            else:
                windows.append((cam, cur_s, cur_e))
                cur_s, cur_e = s, e
        windows.append((cam, cur_s, cur_e))
    out = []
    for cam, s, e in windows:
        while (e - s).total_seconds() > max_len:
            out.append((cam, s, s + dt.timedelta(seconds=max_len)))
            s += dt.timedelta(seconds=max_len)
        if (e - s).total_seconds() >= 1:
            out.append((cam, s, e))
    return sorted(out, key=lambda w: w[1])


async def download_day(client, day, out_root, args):
    day_dir = out_root / day.strftime("%Y/%m/%d")
    if (day_dir / ".complete").exists():
        return
    start = dt.datetime.combine(day, dt.time(), TZ)
    events = await client.get_events(start=start, end=start + dt.timedelta(days=1),
                                     types=[EventType.SMART_DETECT],
                                     smart_detect_types=[SmartDetectObjectType.PERSON])
    events = [e for e in events if e.start.astimezone(TZ).date() == day]
    windows = merge_events(events, args.merge_gap, args.max_len)
    cams = {k: v.name for k, v in client.bootstrap.cameras.items()}
    t0, done, failed, size = time.time(), 0, 0, 0
    for cam, s, e in windows:
        ls = s.astimezone(TZ)
        dest = day_dir / cams.get(cam, cam) / f"{ls:%H-%M-%S}_{(e - s).total_seconds():.0f}s.mp4"
        if dest.exists():
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_suffix(".part")
        for attempt in range(3):
            try:
                await client.get_camera_video(cam, s, e, output_file=part)
                if part.stat().st_size < 1000:
                    raise RuntimeError("文件太小")
                part.rename(dest)
                size += dest.stat().st_size
                done += 1
                break
            except Exception as ex:  # 网络抖动或 UDM 忙，等一下重试
                part.unlink(missing_ok=True)
                if attempt == 2:
                    failed += 1
                    print(f"    失败 {dest.name}: {type(ex).__name__}: {ex}", flush=True)
                else:
                    await asyncio.sleep(10 * (attempt + 1))
        if args.pause:
            await asyncio.sleep(args.pause)
    if failed == 0:
        day_dir.mkdir(parents=True, exist_ok=True)
        (day_dir / ".complete").write_text(dt.datetime.now().isoformat(timespec="seconds"))
    print(f"{day}  事件 {len(events):4d} → 片段 {len(windows):4d}  新下载 {done:4d}  失败 {failed}  "
          f"{size / 2**30:5.2f} GB  {time.time() - t0:5.0f}s", flush=True)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--days", nargs="*", help="只下这几天（覆盖 start/end 之间的其他日期）")
    ap.add_argument("--out", default="/out")
    ap.add_argument("--merge-gap", type=float, default=5)
    ap.add_argument("--max-len", type=float, default=600)
    ap.add_argument("--pause", type=float, default=0.5, help="每个片段之间歇几秒，别给 UDM 太大压力")
    args = ap.parse_args()

    if args.days:
        days = [dt.date.fromisoformat(d) for d in args.days]
    else:
        d0, d1 = dt.date.fromisoformat(args.start), dt.date.fromisoformat(args.end)
        days = [d0 + dt.timedelta(n) for n in range((d1 - d0).days + 1)]

    client = ProtectApiClient(os.environ["UFP_ADDRESS"], 443, os.environ["UFP_USERNAME"],
                              os.environ["UFP_PASSWORD"], verify_ssl=False, store_sessions=False,
                              config_dir=Path("/tmp/ufp"), cache_dir=Path("/tmp/ufp-cache"))
    await client.update()
    try:
        for day in days:
            try:
                await download_day(client, day, Path(args.out), args)
            except Exception as ex:
                print(f"{day}  整天失败，之后重跑会再试: {type(ex).__name__}: {ex}", flush=True)
    finally:
        await client.close_session()


if __name__ == "__main__":
    asyncio.run(main())
