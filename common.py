"""公共函数：读配置、数据库、找片段、解析片段时间。"""
import datetime as dt
import json
import re
import sqlite3
import subprocess
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent

SCHEMA = """
CREATE TABLE IF NOT EXISTS clips(
    path        TEXT PRIMARY KEY,
    day         TEXT,
    camera      TEXT,
    start_ts    REAL,      -- 片段开始的 unix 时间（本地时间解析）
    duration    REAL,
    frames      INTEGER,   -- 抽了多少帧
    faces       INTEGER,   -- 检测到多少张人脸
    hits        INTEGER,   -- 其中多少张是等等
    best_score  REAL,
    scanned_at  TEXT
);
CREATE TABLE IF NOT EXISTS hits(
    path     TEXT,
    t        REAL,         -- 片段内的秒数
    score    REAL,
    face_px  INTEGER,
    PRIMARY KEY(path, t)
);
CREATE INDEX IF NOT EXISTS idx_clips_day ON clips(day);
CREATE TABLE IF NOT EXISTS dailies(
    day        TEXT PRIMARY KEY,
    output     TEXT,
    seconds    REAL,
    segments   INTEGER,
    created_at TEXT
);
"""


def load_config(path=None):
    path = Path(path) if path else HERE / "config.toml"
    with open(path, "rb") as f:
        cfg = tomllib.load(f)
    for k in ("clips_dir", "work_dir", "archive_dir", "photos_dir"):
        cfg[k] = Path(cfg[k]).expanduser()
    cfg["work_dir"].mkdir(parents=True, exist_ok=True)
    cfg["archive_dir"].mkdir(parents=True, exist_ok=True)
    cfg.setdefault("camera_names", {})
    cfg.setdefault("photos_push", {})
    return cfg


def open_db(cfg):
    # 补跑时会有两个 scan.py 同时写，等锁最多 60 秒
    db = sqlite3.connect(cfg["work_dir"] / "dengdeng.db", timeout=60)
    db.executescript(SCHEMA)
    return db


def gallery_path(cfg):
    return cfg["work_dir"] / "gallery.npz"


def iter_day_clips(cfg, day):
    """找出某一天的所有片段。兼容两种目录结构：
    1) 我们配置的  YYYY/MM/DD/<摄像头>/HH-MM-SS_Ns.mp4
    2) 工具默认的  <摄像头>/YYYY-MM-DD/YYYY-MM-DDTHH-MM-SS <类型>.mp4
    """
    root = cfg["clips_dir"]
    y, m, d = day.split("-")
    found = set(root.glob(f"{y}/{m}/{d}/**/*.mp4"))
    found |= set(root.glob(f"*/{day}/*.mp4"))
    return sorted(found)


_HMS_MINE = re.compile(r"^(\d{2})-(\d{2})-(\d{2})_")                 # 14-32-05_37s.mp4 -> 开始时间
_HMS_DEFAULT = re.compile(r"\d{4}-\d{2}-\d{2}T(\d{2})-(\d{2})-(\d{2})")  # 默认格式里是结束时间


def clip_meta(cfg, path, duration):
    """返回 (camera, start_ts)。"""
    path = Path(path)
    rel = path.relative_to(cfg["clips_dir"]).parts
    if len(rel) >= 5 and rel[0].isdigit():          # YYYY/MM/DD/cam/file
        day, camera = "-".join(rel[:3]), rel[3]
    else:                                            # cam/YYYY-MM-DD/file
        camera, day = rel[0], rel[1]
    base = dt.datetime.strptime(day, "%Y-%m-%d")

    m = _HMS_MINE.match(path.name)
    if m:
        h, mi, s = map(int, m.groups())
        return camera, base.replace(hour=h, minute=mi, second=s).timestamp()
    m = _HMS_DEFAULT.search(path.name)
    if m:
        h, mi, s = map(int, m.groups())
        return camera, base.replace(hour=h, minute=mi, second=s).timestamp() - duration
    # 实在解析不出就用文件修改时间（≈片段下载完成时间）
    return camera, path.stat().st_mtime - duration


def ffprobe(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout
    info = json.loads(out)
    has_audio = any(s.get("codec_type") == "audio" for s in info.get("streams", []))
    duration = float(info.get("format", {}).get("duration", 0) or 0)
    return duration, has_audio


def display_camera(cfg, camera):
    return cfg["camera_names"].get(camera, camera)


def main():
    """给 shell 脚本读配置：python common.py [--config X] work_dir / photos_push.host"""
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("key")
    args = ap.parse_args()
    v = load_config(args.config)
    for k in args.key.split("."):
        v = v.get(k, "") if isinstance(v, dict) else ""
    print(v)


if __name__ == "__main__":
    main()
