"""第一步：用等等的照片建立人脸库。

用法：
    python enroll.py

照片放在 config.toml 里 photos_dir 指定的目录，jpg/png 都行（iPhone 的 HEIC 先转成 jpg）。
每张照片里如果有多张脸，取最大的那张。
跑完会打印每张照片和其他照片的平均相似度，明显偏低的那张多半是认错了脸或者太糊，删掉重跑。
"""
import argparse
import sys

import cv2
import numpy as np

from common import gallery_path, load_config
from scan import load_face_app

EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}


def imread(path):
    # cv2.imread 不支持中文路径，用 imdecode 绕过去
    data = np.fromfile(str(path), dtype=np.uint8)
    return cv2.imdecode(data, cv2.IMREAD_COLOR)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    args = ap.parse_args()
    cfg = load_config(args.config)

    photos = sorted(p for p in cfg["photos_dir"].rglob("*") if p.suffix.lower() in EXTS)
    if not photos:
        sys.exit(f"在 {cfg['photos_dir']} 里没找到照片")

    app = load_face_app(cfg)
    embs, names = [], []
    for p in photos:
        img = imread(p)
        if img is None:
            print(f"  读不了，跳过: {p.name}")
            continue
        faces = app.get(img)
        if not faces:
            print(f"  没检测到人脸，跳过: {p.name}")
            continue
        f = max(faces, key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]))
        embs.append(f.normed_embedding)
        names.append(p.name)

    if len(embs) < 5:
        sys.exit(f"有效照片只有 {len(embs)} 张，至少要 5 张，建议 15–20 张")

    E = np.stack(embs).astype(np.float32)
    sim = E @ E.T
    np.fill_diagonal(sim, np.nan)
    mean_sim = np.nanmean(sim, axis=1)

    print(f"\n登记了 {len(embs)} 张。每张与其他照片的平均相似度：")
    for n, s in sorted(zip(names, mean_sim), key=lambda x: x[1]):
        flag = "  <- 偏低，检查一下是不是认错了脸" if s < 0.35 else ""
        print(f"  {s:.3f}  {n}{flag}")

    np.savez(gallery_path(cfg), embs=E, names=np.array(names))
    print(f"\n人脸库已保存: {gallery_path(cfg)}")


if __name__ == "__main__":
    main()
