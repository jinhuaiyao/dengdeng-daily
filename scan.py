"""第二步：扫描某一天的片段，找出有等等的时刻，写入 SQLite。

用法：
    python scan.py                    # 默认扫昨天
    python scan.py --day 2026-10-17
    python scan.py --day 2026-10-17 --rescan   # 改了阈值或人脸库后重扫

已经扫过的片段会跳过，所以白天可以随时多跑几次。
每个检测到人脸的片段会存一张"最像等等"的截图到 work_dir/thumbs/<日期>/，
文件名开头是相似度，用来调阈值（见 README）。
"""
import argparse
import datetime as dt
import sys
import time

import cv2
import numpy as np

from common import clip_meta, gallery_path, iter_day_clips, load_config, open_db


def load_face_app(cfg):
    import onnxruntime as ort
    from insightface.app import FaceAnalysis

    s = cfg["scan"]
    # 默认会用满所有核（32 线程时 load 冲到 30），限制线程数并关掉空转，别抢其他服务的 CPU
    threads = int(s.get("threads", 8))
    cv2.setNumThreads(1)
    so = ort.SessionOptions()
    so.intra_op_num_threads = threads
    so.inter_op_num_threads = 1
    so.add_session_config_entry("session.intra_op.allow_spinning", "0")
    app = FaceAnalysis(
        name="buffalo_l",
        allowed_modules=["detection", "recognition"],
        providers=s.get("providers", ["CPUExecutionProvider"]),
        sess_options=so,
    )
    app.prepare(ctx_id=0, det_size=(s["det_size"], s["det_size"]))
    return app


def scan_clip(app, gallery, path, cfg):
    s = cfg["scan"]
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise RuntimeError("打不开视频")
    fps = cap.get(cv2.CAP_PROP_FPS) or 15.0
    nframes = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
    step = max(1, round(fps / s["sample_fps"]))

    hits, frames, faces = [], 0, 0
    best_score, best_img = -1.0, None
    idx = 0
    while cap.grab():
        if idx % step == 0:
            ok, frame = cap.retrieve()
            if ok:
                frames += 1
                t = idx / fps
                for f in app.get(frame):
                    x1, y1, x2, y2 = f.bbox.astype(int)
                    face_px = int(min(x2 - x1, y2 - y1))
                    if face_px < s["min_face_px"]:
                        continue
                    faces += 1
                    # 和人脸库里每张照片比，取最高分（孩子各角度差异大，比取平均更稳）
                    score = float(np.max(gallery @ f.normed_embedding))
                    if score >= s["threshold"]:
                        hits.append((round(t, 2), score, face_px))
                    if score > best_score:
                        best_score = score
                        best_img = frame.copy()
                        color = (0, 200, 0) if score >= s["threshold"] else (0, 0, 255)
                        cv2.rectangle(best_img, (x1, y1), (x2, y2), color, 3)
        idx += 1
    cap.release()

    duration = (nframes / fps) if nframes > 0 else idx / fps
    # 同一秒里可能有多张脸命中（比如镜子），只留最高分
    dedup = {}
    for t, sc, px in hits:
        if t not in dedup or sc > dedup[t][0]:
            dedup[t] = (sc, px)
    hits = [(t, sc, px) for t, (sc, px) in sorted(dedup.items())]
    return duration, frames, faces, hits, best_score, best_img


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--day", default=(dt.date.today() - dt.timedelta(days=1)).isoformat())
    ap.add_argument("--rescan", action="store_true", help="忽略已扫描记录，全部重扫")
    ap.add_argument("--config")
    args = ap.parse_args()

    cfg = load_config(args.config)
    gp = gallery_path(cfg)
    if not gp.exists():
        sys.exit("还没有人脸库，先运行 python enroll.py")
    gallery = np.load(gp)["embs"].astype(np.float32)

    db = open_db(cfg)
    clips = iter_day_clips(cfg, args.day)
    if args.rescan:
        db.execute("DELETE FROM hits WHERE path IN (SELECT path FROM clips WHERE day=?)", (args.day,))
        db.execute("DELETE FROM clips WHERE day=?", (args.day,))
        db.commit()
    done = {r[0] for r in db.execute("SELECT path FROM clips WHERE day=?", (args.day,))}
    todo = [c for c in clips if str(c) not in done]
    print(f"{args.day}: 共 {len(clips)} 个片段，待扫描 {len(todo)} 个")
    if not todo:
        return

    thumbs = cfg["work_dir"] / "thumbs" / args.day
    thumbs.mkdir(parents=True, exist_ok=True)
    app = load_face_app(cfg)

    t0 = time.time()
    total_hits = 0
    for i, path in enumerate(todo, 1):
        try:
            duration, frames, faces, hits, best, best_img = scan_clip(app, gallery, path, cfg)
        except Exception as e:  # 单个坏文件不影响整天
            print(f"  [{i}/{len(todo)}] 跳过 {path.name}: {e}")
            continue
        camera, start_ts = clip_meta(cfg, path, duration)
        db.execute(
            "INSERT OR REPLACE INTO clips VALUES (?,?,?,?,?,?,?,?,?,?)",
            (str(path), args.day, camera, start_ts, duration, frames, faces, len(hits),
             best if faces else None, dt.datetime.now().isoformat(timespec="seconds")),
        )
        db.executemany(
            "INSERT OR REPLACE INTO hits VALUES (?,?,?,?)",
            [(str(path), t, sc, px) for t, sc, px in hits],
        )
        db.commit()
        if best_img is not None:
            hhmmss = dt.datetime.fromtimestamp(start_ts).strftime("%H%M%S")
            name = f"{best:.3f}_{hhmmss}_{camera}.jpg"
            ok, buf = cv2.imencode(".jpg", best_img, [cv2.IMWRITE_JPEG_QUALITY, 80])
            if ok:
                buf.tofile(str(thumbs / name))
        total_hits += len(hits)
        mark = f"命中 {len(hits)} 秒" if hits else "-"
        print(f"  [{i}/{len(todo)}] {path.name}  {duration:5.0f}s  脸{faces:3d}  {mark}")

    print(f"完成，用时 {time.time() - t0:.0f}s，新增命中 {total_hits} 秒")


if __name__ == "__main__":
    main()
