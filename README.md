# 等等每日合集

从 [unifi-protect-backup](https://github.com/ep1cman/unifi-protect-backup) 拉下来的 person 片段里，用人脸识别自动找出有孩子（等等）的时刻，每天剪一个 1–3 分钟的合集，再推送到 Mac 的"照片"App，经 iCloud 出现在 iPhone 相册里。识别和剪辑全在家里的小主机上跑，视频不经过任何云服务（除了你自己的 iCloud 照片）。

*Daily highlight reels of your kid from UniFi Protect footage: InsightFace face matching + ffmpeg, runs fully local, optional push to Apple Photos.*

## 文件一览

| 文件 | 作用 |
|---|---|
| `enroll.py` | 用孩子的照片建人脸库 |
| `scan.py` | 扫某一天的片段，命中写进 SQLite，存每个片段最像的一帧 |
| `highlight.py` | 挑段、剪辑、加日期封面，输出当天合集 |
| `pending_days.py` | 列出还没出合集、片段已下载完整的日期 |
| `run_daily.sh` | cron 每天跑：处理所有待处理日期，再推送到照片 |
| `push_to_photos.sh` + `import_photos.applescript` | 把合集 scp 到 Mac 并导入照片 App 的相簿 |
| `download_history.py` / `.sh` | 从 Protect 按天下载历史录像里的 person 事件 |
| `run_history.sh` | 历史录像的全量处理（边下载边扫，可并行） |
| `face_candidates.py` | 把摄像头里高分人脸拼成一张图，人工确认后加进人脸库 |
| `config.example.toml` | 配置示例，复制成 `config.toml` |

```
clips/年/月/日/摄像头/*.mp4
        │  scan.py      InsightFace 每秒抽 1 帧，和人脸库比对，命中写入 SQLite
        ▼
work/dengdeng.db  +  work/thumbs/日期/*.jpg（每个片段最像等等的一帧）
        │  highlight.py 合并命中 → 挑段 → ffmpeg 剪辑拼接
        ▼
archive/年/月/日/等等_日期.mp4  +  segments.json  +  photos/
```

## 1. 安装（Debian/Ubuntu 小主机）

```bash
sudo apt install -y python3-venv python3-dev build-essential ffmpeg fonts-noto-cjk
cd ~/dengdeng-daily
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
chmod +x *.sh
cp config.example.toml config.toml
```

**模型下载：** 第一次运行会从 GitHub 下载 `buffalo_l.zip`（约 280MB）。国内下不动的话，手动下载后解压到 `~/.insightface/models/buffalo_l/`（目录里应该直接是 5 个 .onnx 文件）。

然后改 `config.toml` 里的四个路径和 `name`。`config.toml` 不进 git。

## 2. 建人脸库

往 `photos_dir` 里放 15–20 张等等的照片：

- 正脸、侧脸、低头、抬头都要有；室内灯光下的、白天的都要有
- **最好有几张是摄像头截图**——摄像头一般装得高、俯视角度，和手机照片差别很大，加进去识别率提升最明显
- 最近半年内的照片，太小时候的不要
- 一张照片里有好几个人也没关系，脚本取最大的那张脸；所以合影最好裁一下

```bash
python enroll.py
```

会打印每张照片和其他照片的平均相似度。某一张明显偏低（< 0.35），多半是认错了人或太糊，删掉重跑。

## 3. 先手动跑一天，调阈值

```bash
python scan.py --day 2026-10-17
```

然后打开 `work/thumbs/2026-10-17/`。每个有人脸的片段存了一张图，**文件名开头就是相似度**，绿框表示判为等等、红框表示不是。按文件名排序看一遍：

- 高分区里混进了别人（妈妈、来玩的小朋友）→ 调高 `threshold`
- 低分区（红框）里有不少明明是等等 → 调低 `threshold`，或者把这些截图里清楚的几张加进 photos 重新 enroll

改完阈值用 `--rescan` 重扫。一般经过一两轮会稳定在 0.40–0.50 之间。

```bash
python highlight.py --day 2026-10-17 --dry-run   # 先看挑了哪些段
python highlight.py --day 2026-10-17             # 真正生成
```

## 4. 每天自动跑

```bash
mkdir -p ~/logs
crontab -e
# 每天 01:30 处理前一天（路径换成自己的）
30 1 * * * $HOME/dengdeng-daily/run_daily.sh >> $HOME/logs/dengdeng_daily.log 2>&1
```

run_daily.sh 会自动处理所有还没出合集、片段已下载完整的日期（备份积压或某天没跑成都会补上），上一次没跑完时新的一次会直接跳过。只处理某一天：`./run_daily.sh 2026-10-15`。scan 会跳过已扫过的片段，重复跑没关系。

一天里没有识别到孩子的日期也会记一笔（不出合集），之后不会重复扫。

## 5. 推送到 iPhone 相册（可选）

需要一台登录了 iCloud 照片的 Mac，和小主机在同一个网段：

1. Mac 上打开"系统设置 → 通用 → 共享 → 远程登录"
2. 小主机上 `ssh-copy-id 用户名@Mac的IP`，确认 `ssh 用户名@Mac的IP` 不用输密码
3. `config.toml` 的 `[photos_push]` 里填 `host`
4. 手动跑一次 `./push_to_photos.sh`。第一次 macOS 会弹窗问"是否允许 sshd 控制照片"，在 Mac 上点允许（没人点的话会报 AppleEvent 超时，点完重跑就行）

推送时会把视频的拍摄时间写成当天 21:00，所以在 iPhone 的时间线上排在那一天。推送过的视频会在 archive 当天目录里留 `.pushed_to_photos` 标记，不会重复导入；Mac 睡眠时推送失败，下次自动重试。想重新推送某一天，删掉那个标记再跑。

照片 App 的预览图是它自己从视频里挑的一帧，不一定是日期封面，这个控制不了。

## 6. 处理历史录像（可选）

unifi-protect-backup 只会按保留期往前补几十天。UDM/NVR 硬盘里更早的录像可以用 `download_history.py` 按天下载 person 事件，它跑在 unifi-protect-backup 的镜像里（镜像自带 uiprotect 库），登录信息直接从正在运行的备份容器里读：

```bash
cp config.toml config_history.toml        # 只改 clips_dir / work_dir / archive_dir 三个路径，放到大硬盘上
./download_history.sh --start 2025-03-24 --end 2025-12-31     # 每下完一天写一个 .complete 标记
nohup ./run_history.sh >> ~/logs/dengdeng_history.log 2>&1 &  # 边下边扫，默认两个日期并行
```

两个脚本都能随时中断重跑。备份容器不叫 `protect-backup` 的话加 `BACKUP_CONTAINER=名字`。

孩子长得快，一年前的样子和现在的照片差别很大，识别率会掉。可以先用现有人脸库扫一遍，再把高分的摄像头人脸拼成图人工确认，确认后加进这份历史配置自己的人脸库：

```bash
python face_candidates.py --config config_history.toml --min-score 0.5   # 生成 work/candidates/mosaic.jpg
python face_candidates.py --config config_history.toml --add --exclude 3 17   # 不是孩子的编号写在 --exclude 后面
python scan.py --config config_history.toml --day 2025-05-01 --rescan
```

## 合集怎么挑的

1. 同一片段里间隔 5 秒内的命中合并成一段，前留 2 秒、后留 3 秒；单段最长 15 秒，取命中最密的那 15 秒
2. 先保证**每个有等等出现的小时至少一段**（早上出门、放学回来、写作业、晚饭、睡前……），合集才像"一天"
3. 再按得分（命中秒数 × 相似度，脸越大越清楚略加分）补到 2 分钟，最多 3 分钟
4. 开头是 2.5 秒的日期封面（当天最亮的一帧 + 大字日期，照片 App 的预览图就是它），之后按时间顺序拼接，段间淡入淡出。左下角的"日期 时间 摄像头"标签默认关闭（摄像头画面自带时间），需要的话把 `show_label` 改成 true

想要更长或更短，改 `[highlight]` 里的 `target_seconds` / `max_seconds`。

## 速度和 CPU 占用

识别默认用 8 个线程（`[scan] threads`），并且以 `nice 19` + `ionice idle` 运行，不会挤占同一台机器上的其他服务。onnxruntime 默认会用满所有核并且空转等待，load 能冲到 30，所以这里关掉了 spinning。

实测（Xeon 32 线程）：8 线程每帧约 0.33 秒，用满所有核 0.24 秒、4 线程 0.56 秒。一天两三百个片段，一小时左右跑完。如果太慢：

- `sample_fps` 改成 0.5
- 在 unifi-protect-backup 里排除看不到孩子的摄像头（门口、车库）
- 有 NVIDIA 显卡：`pip install onnxruntime-gpu`，providers 改成 CUDA

## 已知局限

- **只认脸。** 背对摄像头、离得太远、戴帽子低头的时刻会漏掉。片段前后的余量能补回一部分。如果以后发现漏得多，可以加人体追踪（同一个人在片段里被认出一次，整段跟踪都算），这是下一步可以改进的地方
- **孩子长得快。** 每半年往 photos 里补一批新的摄像头截图，重新 `enroll.py`
- **只在 Linux 上跑过。** 脚本用了 `flock`、`ionice`、`mapfile`，macOS 上跑需要改
- **时区。** 片段时间是从文件名解析的。先确认合集里打的时间和实际一致；不对的话检查小主机和 UDM 的时区设置

## 隐私

- `photos/`、`config*.toml`（除了示例）、所有视频、人脸库、数据库都在 `.gitignore` 里，不会进仓库
- Protect 的账号密码不写在本仓库任何地方：日常备份由 unifi-protect-backup 管，历史下载临时从它的容器里读
