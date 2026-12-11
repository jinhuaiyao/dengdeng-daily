"""从已扫描的摄像头片段里截出高分人脸，做成编号拼图，人工确认后补进人脸库。

孩子长得快，用今年的照片认去年的录像分数会偏低。办法是：先用现有人脸库扫一遍，
把得分很高（基本不会认错）的摄像头人脸截出来，人工确认后加进人脸库，再重扫。

用法：
    python face_candidates.py --config config_history.toml              # 生成 work_dir/candidates/mosaic.jpg + candidates.npz
    python face_candidates.py --config config_history.toml --add --exclude 3 17
        # 确认拼图后：把除了 3、17 号以外的人脸加进 work_dir/gallery.npz（原文件备份为 gallery_before_candidates.npz）
"""
import argparse
import datetime as dt
import shutil
import sys
from collections import defaultdict

import cv2
import numpy as np

from common import gallery_path, load_config, open_db
from scan import load_face_app

TILE = 180


def collect(cfg, app, gallery, min_score, per_day, per_month):
    db = open_db(cfg)
    rows = db.execute("""SELECT h.path, h.t, h.score, c.start_ts, c.day FROM hits h JOIN clips c USING(path)
                         WHERE h.score >= ? ORDER BY h.score DESC""", (min_score,)).fetchall()
    # 每个片段只取得分最高的一帧；每天、每月限量，让各个时期都有代表
    best_per_clip = {}
    for path, t, score, start_ts, day in rows:
        if path not in best_per_clip:
            best_per_clip[path] = (path, t, score, start_ts, day)
    per_d, per_m, picked = defaultdict(int), defaultdict(int), []
    for c in sorted(best_per_clip.values(), key=lambda c: -c[2]):
        if per_d[c[4]] < per_day and per_m[c[4][:7]] < per_month:
            per_d[c[4]] += 1
            per_m[c[4][:7]] += 1
            picked.append(c)
    picked.sort(key=lambda c: c[3])

    tiles, embs, labels = [], [], []
    for path, t, _, start_ts, day in picked:
        cap = cv2.VideoCapture(path)
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, frame = cap.read()
        cap.release()
        if not ok:
            continue
        faces = app.get(frame)
        if not faces:
            continue
        scores = [float(np.max(gallery @ f.normed_embedding)) for f in faces]
        i = int(np.argmax(scores))
        if scores[i] < min_score:
            continue
        f = faces[i]
        x1, y1, x2, y2 = f.bbox
        cx, cy, half = (x1 + x2) / 2, (y1 + y2) / 2, max(x2 - x1, y2 - y1) * 0.9
        H, W = frame.shape[:2]
        a, b = int(max(0, cx - half)), int(max(0, cy - half))
        crop = frame[b:int(min(H, cy + half)), a:int(min(W, cx + half))]
        tile = cv2.resize(crop, (TILE, TILE))
        n = len(tiles)
        when = dt.datetime.fromtimestamp(start_ts + t).strftime("%m-%d %H:%M")
        cv2.rectangle(tile, (0, TILE - 24), (TILE, TILE), (0, 0, 0), -1)
        cv2.putText(tile, f"#{n} {when} {scores[i]:.2f}", (4, TILE - 7),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1, cv2.LINE_AA)
        tiles.append(tile)
        embs.append(f.normed_embedding)
        labels.append(f"#{n} {day} {when} {scores[i]:.3f} {path}")
    return tiles, embs, labels


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--min-score", type=float, default=0.5)
    ap.add_argument("--per-day", type=int, default=5)
    ap.add_argument("--per-month", type=int, default=8)
    ap.add_argument("--add", action="store_true", help="把 candidates.npz 里的人脸加进人脸库")
    ap.add_argument("--exclude", type=int, nargs="*", default=[], help="拼图里不是等等的编号")
    args = ap.parse_args()
    cfg = load_config(args.config)
    out = cfg["work_dir"] / "candidates"
    gp = gallery_path(cfg)

    if args.add:
        cand = np.load(out / "candidates.npz")
        keep = [i for i in range(len(cand["embs"])) if i not in set(args.exclude)]
        g = np.load(gp)
        backup = cfg["work_dir"] / "gallery_before_candidates.npz"
        if not backup.exists():
            shutil.copy2(gp, backup)
        embs = np.concatenate([g["embs"], cand["embs"][keep]]).astype(np.float32)
        names = np.concatenate([g["names"], np.array([f"cam_{cand['labels'][i]}" for i in keep])])
        np.savez(gp, embs=embs, names=names)
        print(f"加入 {len(keep)} 张（排除 {sorted(set(args.exclude))}），人脸库现在 {len(embs)} 张: {gp}")
        return

    gallery = np.load(gp)["embs"].astype(np.float32)
    app = load_face_app(cfg)
    tiles, embs, labels = collect(cfg, app, gallery, args.min_score, args.per_day, args.per_month)
    if not tiles:
        sys.exit("没有达到分数的人脸")
    out.mkdir(parents=True, exist_ok=True)
    cols = 8
    rows = [tiles[i:i + cols] for i in range(0, len(tiles), cols)]
    rows[-1] += [np.zeros_like(tiles[0])] * (cols - len(rows[-1]))
    cv2.imwrite(str(out / "mosaic.jpg"), np.vstack([np.hstack(r) for r in rows]), [cv2.IMWRITE_JPEG_QUALITY, 88])
    np.savez(out / "candidates.npz", embs=np.stack(embs).astype(np.float32), labels=np.array(labels))
    (out / "candidates.txt").write_text("\n".join(labels), encoding="utf-8")
    months = defaultdict(int)
    for l in labels:
        months[l.split()[1][:7]] += 1
    print(f"{len(tiles)} 张人脸 → {out / 'mosaic.jpg'}")
    print("各月数量:", dict(sorted(months.items())))


if __name__ == "__main__":
    main()
