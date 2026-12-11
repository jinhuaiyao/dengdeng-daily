"""第三步：从当天的命中记录里挑片段，剪成 1–3 分钟的"每日合集"。

用法：
    python highlight.py                    # 默认处理昨天
    python highlight.py --day 2026-10-17
    python highlight.py --day 2026-10-17 --dry-run   # 只打印挑了哪些段，不剪

挑选逻辑：
  1. 每个片段里，相邻命中（间隔 < merge_gap 秒）合并成一段，前后各留几秒余量；
     太长的段只保留"命中最密集"的 max_segment 秒。
  2. 先保证每个有等等出现的小时至少挑一段（让合集覆盖一整天，而不是全是晚饭那半小时），
  3. 再按得分从高到低补满 target_seconds，不超过 max_seconds。
  4. 最后按时间顺序拼接，每段左下角打上时间和摄像头名，段与段之间淡入淡出。
"""
import argparse
import datetime as dt
import json
import shutil
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

from common import display_camera, ffprobe, load_config, open_db


def build_segments(cfg, rows):
    h = cfg["highlight"]
    by_clip = defaultdict(list)
    meta = {}
    for path, t, score, face_px, start_ts, duration, camera in rows:
        by_clip[path].append((t, score, face_px))
        meta[path] = (start_ts, duration, camera)

    segs = []
    for path, hits in by_clip.items():
        start_ts, duration, camera = meta[path]
        hits.sort()
        groups, cur = [], [hits[0]]
        for hit in hits[1:]:
            if hit[0] - cur[-1][0] <= h["merge_gap"]:
                cur.append(hit)
            else:
                groups.append(cur)
                cur = [hit]
        groups.append(cur)

        for g in groups:
            a = max(0.0, g[0][0] - h["pad_before"])
            b = min(duration, g[-1][0] + h["pad_after"])
            if b - a > h["max_segment"]:
                # 滑动窗口，找命中分数之和最大的 max_segment 秒
                best_a, best_sum = a, -1.0
                for t0, _, _ in g:
                    wa = max(a, t0 - h["pad_before"])
                    wb = wa + h["max_segment"]
                    s = sum(sc for t, sc, _ in g if wa <= t <= wb)
                    if s > best_sum:
                        best_a, best_sum = wa, s
                a, b = best_a, min(best_a + h["max_segment"], duration)
            if b - a < h["min_segment"]:
                mid = (a + b) / 2
                a = max(0.0, mid - h["min_segment"] / 2)
                b = min(duration, a + h["min_segment"])
            if b - a < 1.5:   # 片段本身太短，放弃
                continue
            inside = [x for x in g if a <= x[0] <= b]
            # 得分 = 命中秒数×相似度，脸越大（越近越清楚）略加分
            score = sum(sc for _, sc, _ in inside) * (1 + min(max(px for *_, px in inside), 200) / 400)
            segs.append({
                "path": path, "camera": camera, "start": round(a, 2), "end": round(b, 2),
                "abs_ts": start_ts + a, "score": round(score, 3), "hit_seconds": len(inside),
            })
    return segs


def select(cfg, segs):
    h = cfg["highlight"]
    chosen, total = [], 0.0

    def take(s):
        nonlocal total
        chosen.append(s)
        total += s["end"] - s["start"]

    by_hour = defaultdict(list)
    for s in segs:
        by_hour[dt.datetime.fromtimestamp(s["abs_ts"]).hour].append(s)
    # 第一轮：每个小时挑得分最高的一段
    firsts = sorted((max(v, key=lambda s: s["score"]) for v in by_hour.values()),
                    key=lambda s: s["score"], reverse=True)
    for s in firsts:
        if total + (s["end"] - s["start"]) <= h["max_seconds"]:
            take(s)
    # 第二轮：按分数补满目标时长
    for s in sorted(segs, key=lambda s: s["score"], reverse=True):
        if total >= h["target_seconds"]:
            break
        if s in chosen:
            continue
        if total + (s["end"] - s["start"]) <= h["max_seconds"]:
            take(s)
    return sorted(chosen, key=lambda s: s["abs_ts"]), total


def render_part(cfg, seg, out, tmpdir, idx):
    h = cfg["highlight"]
    W, H = h["width"], h["height"]
    length = seg["end"] - seg["start"]
    fade = min(0.4, length / 4)
    _, has_audio = ffprobe(seg["path"])

    vf = [f"scale={W}:{H}:force_original_aspect_ratio=decrease",
          f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2", "fps=30", "setsar=1"]
    font = Path(h.get("font", ""))
    if font.is_file() and h.get("show_label", True):
        label = dt.datetime.fromtimestamp(seg["abs_ts"]).strftime("%m-%d %H:%M") + "  " + display_camera(cfg, seg["camera"])
        txt = Path(tmpdir) / f"label_{idx}.txt"
        txt.write_text(label, encoding="utf-8")
        vf.append(f"drawtext=fontfile='{font}':textfile='{txt}':x=24:y=h-th-24:fontsize=30:"
                  "fontcolor=white:box=1:boxcolor=black@0.45:boxborderw=10")
    vf += [f"fade=t=in:st=0:d={fade}", f"fade=t=out:st={length - fade:.2f}:d={fade}"]

    cmd = ["ffmpeg", "-y", "-loglevel", "error",
           "-ss", f"{seg['start']}", "-t", f"{length}", "-i", seg["path"]]
    if has_audio:
        a_in = "[0:a]"
    else:  # 没有音轨的片段补一段静音，否则 concat 时音视频会错位
        cmd += ["-f", "lavfi", "-t", f"{length}", "-i", "anullsrc=r=48000:cl=stereo"]
        a_in = "[1:a]"
    af = (f"aresample=48000,aformat=channel_layouts=stereo,"
          f"afade=t=in:st=0:d={fade},afade=t=out:st={length - fade:.2f}:d={fade}")
    cmd += ["-filter_complex", f"[0:v]{','.join(vf)}[v];{a_in}{af}[a]",
            "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "96k", "-ar", "48000", "-shortest", str(out)]
    subprocess.run(cmd, check=True)


WEEKDAYS = "一二三四五六日"


def pick_cover_frame(chosen, out_jpg):
    """从选中的段里挑一帧做封面：等等得分高、画面亮、有颜色（白天彩色画面优先于夜视黑白）。"""
    import cv2

    best_q, best_frame = -1.0, None
    for s in chosen:
        cap = cv2.VideoCapture(s["path"])
        for frac in (0.35, 0.5, 0.65):
            cap.set(cv2.CAP_PROP_POS_MSEC, (s["start"] + (s["end"] - s["start"]) * frac) * 1000)
            ok, frame = cap.read()
            if not ok:
                continue
            hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
            bright, sat = float(hsv[..., 2].mean()), float(hsv[..., 1].mean())
            q = s["score"] * min(bright / 110, 1.0) * (0.4 + min(sat / 50, 1.0))
            if q > best_q:
                best_q, best_frame = q, frame
        cap.release()
    if best_frame is None:
        return False
    return cv2.imwrite(str(out_jpg), best_frame)


def render_cover(cfg, day, chosen, out, tmpdir):
    """片头封面：当天最好的一帧 + 大字日期。照片 App 用视频第一帧做预览图，所以第一帧不能是黑的。"""
    h = cfg["highlight"]
    W, H = h["width"], h["height"]
    length, fade = 2.5, 0.4
    img = Path(tmpdir) / "cover.jpg"
    if not pick_cover_frame(chosen, img):
        return False

    d = dt.date.fromisoformat(day)
    vf = [f"scale={W}:{H}:force_original_aspect_ratio=decrease",
          f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2", "setsar=1", "format=yuv420p",
          f"drawbox=x=0:y=ih-{H * 0.36:.0f}:w=iw:h={H * 0.36:.0f}:color=black@0.5:t=fill"]
    font = Path(h.get("font", ""))
    bold = Path(h.get("font_bold", str(font).replace("Regular", "Bold")))
    if not bold.is_file():
        bold = font
    if font.is_file():
        big = Path(tmpdir) / "cover_big.txt"
        small = Path(tmpdir) / "cover_small.txt"
        big.write_text(f"{d.month}月{d.day}日  周{WEEKDAYS[d.weekday()]}", encoding="utf-8")
        small.write_text(f"{d.year}  ·  {cfg['name']}的一天", encoding="utf-8")
        vf += [f"drawtext=fontfile='{bold}':textfile='{big}':fontsize={H // 7}:fontcolor=white:"
               f"x=(w-tw)/2:y=h-{H * 0.36:.0f}+{H * 0.05:.0f}",
               f"drawtext=fontfile='{font}':textfile='{small}':fontsize={H // 20}:fontcolor=white@0.9:"
               f"x=(w-tw)/2:y=h-{H * 0.09:.0f}-th"]
    vf.append(f"fade=t=out:st={length - fade}:d={fade}")   # 只淡出，第一帧保持完整画面

    subprocess.run(["ffmpeg", "-y", "-loglevel", "error",
                    "-loop", "1", "-framerate", "30", "-t", f"{length}", "-i", str(img),
                    "-f", "lavfi", "-t", f"{length}", "-i", "anullsrc=r=48000:cl=stereo",
                    "-filter_complex", f"[0:v]{','.join(vf)}[v]", "-map", "[v]", "-map", "1:a",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p", "-r", "30",
                    "-c:a", "aac", "-b:a", "96k", "-ar", "48000", "-shortest", str(out)], check=True)
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--day", default=(dt.date.today() - dt.timedelta(days=1)).isoformat())
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--config")
    args = ap.parse_args()
    cfg = load_config(args.config)
    db = open_db(cfg)

    rows = db.execute(
        """SELECT h.path, h.t, h.score, h.face_px, c.start_ts, c.duration, c.camera
           FROM hits h JOIN clips c USING(path) WHERE c.day = ?""", (args.day,)).fetchall()
    if not rows:
        print(f"{args.day}: 没有识别到{cfg['name']}，不生成合集")
        if not args.dry_run:  # 记一笔，run_daily.sh 补跑时就不会每天重复处理这天
            db.execute("INSERT OR REPLACE INTO dailies VALUES (?,?,?,?,?)",
                       (args.day, None, 0, 0, dt.datetime.now().isoformat(timespec="seconds")))
            db.commit()
        return

    segs = build_segments(cfg, rows)
    chosen, total = select(cfg, segs)
    print(f"{args.day}: 候选 {len(segs)} 段，选中 {len(chosen)} 段，共 {total:.0f} 秒")
    for s in chosen:
        t = dt.datetime.fromtimestamp(s["abs_ts"]).strftime("%H:%M:%S")
        print(f"  {t}  {display_camera(cfg, s['camera']):<12} {s['end'] - s['start']:5.1f}s  score={s['score']}")
    if args.dry_run or not chosen:
        return

    y, m, d = args.day.split("-")
    outdir = cfg["archive_dir"] / y / m / d
    outdir.mkdir(parents=True, exist_ok=True)
    final = outdir / f"{cfg['name']}_{args.day}.mp4"

    with tempfile.TemporaryDirectory(prefix="dengdeng_") as tmp:
        parts = []
        cover = Path(tmp) / "part_cover.mp4"
        try:
            if render_cover(cfg, args.day, chosen, cover, tmp):
                parts.append(cover)
        except subprocess.CalledProcessError as e:
            print(f"  封面生成失败，跳过: {e}")
        for i, s in enumerate(chosen):
            part = Path(tmp) / f"part_{i:03d}.mp4"
            try:
                render_part(cfg, s, part, tmp, i)
                parts.append(part)
            except subprocess.CalledProcessError as e:
                print(f"  剪辑失败，跳过 {Path(s['path']).name}: {e}")
        if not parts or parts == [cover]:
            sys.exit("所有片段都剪辑失败")
        lst = Path(tmp) / "list.txt"
        lst.write_text("".join(f"file '{p}'\n" for p in parts), encoding="utf-8")
        tmp_out = Path(tmp) / "final.mp4"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
                        "-i", str(lst), "-c", "copy", "-movflags", "+faststart", str(tmp_out)], check=True)
        shutil.move(str(tmp_out), final)

    # 顺手把当天命中的最佳截图拷到存档目录，方便以后翻看
    thumbs_src = cfg["work_dir"] / "thumbs" / args.day
    thr = cfg["scan"]["threshold"]
    if thumbs_src.is_dir():
        tdir = outdir / "photos"
        tdir.mkdir(exist_ok=True)
        for p in thumbs_src.glob("*.jpg"):
            try:
                if float(p.name.split("_")[0]) >= thr + 0.05:
                    shutil.copy2(p, tdir / p.name)
            except ValueError:
                pass

    (outdir / "segments.json").write_text(json.dumps({
        "day": args.day, "seconds": round(total, 1),
        "segments": [{**s, "time": dt.datetime.fromtimestamp(s["abs_ts"]).isoformat(timespec="seconds")}
                     for s in chosen],
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    db.execute("INSERT OR REPLACE INTO dailies VALUES (?,?,?,?,?)",
               (args.day, str(final), total, len(chosen), dt.datetime.now().isoformat(timespec="seconds")))
    db.commit()
    print(f"合集已生成: {final}")


if __name__ == "__main__":
    main()
