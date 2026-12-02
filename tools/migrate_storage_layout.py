# -*- coding: utf-8 -*-
"""存储布局迁移：把已有文件迁到新命名规范。

**幂等**：已经迁过的文件不会再动，可以反复跑。

迁三处：
    1. 话题段  ep_20261202_004702_9952.md -> 2026-12-02-004702-9952.md
    2. 提示池  hints/<scope>/h_xxx.json -> hints/<scope>/<YYYY-MM>/h_xxx.json
    3. 投递口  inbox_X/h_xxx.json        -> inbox_X/<YYYY-MM>/h_xxx.json
    4. 旧索引  *.vec.npy / *.meta.json   -> 删掉（sync 会按新载体重建）
"""
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(r"E:\PersonalProgram\第三把椅子")


def migrate_episodes(memories: Path) -> int:
    n = 0
    pat = re.compile(r"^ep_(\d{8})_(\d{6})_([0-9a-f]{4,8})\.md$")
    for p in sorted(memories.rglob("ep_*.md")):
        m = pat.match(p.name)
        if not m:
            continue
        d, t, h = m.groups()
        new = p.with_name(f"{d[:4]}-{d[4:6]}-{d[6:]}-{t[:2]}-{t[2:4]}-{t[4:]}-{h}.md")
        if new.exists():
            p.unlink()
            continue
        p.rename(new)
        # frontmatter 里的 episode_id 也要跟着改
        try:
            body = new.read_text(encoding="utf-8")
            body = body.replace(f"episode_id: ep_{d}_{t}_{h}",
                                f"episode_id: {d[:4]}-{d[4:6]}-{d[6:]}-{t[:2]}-{t[2:4]}-{t[4:]}-{h}")
            new.write_text(body, encoding="utf-8")
        except OSError:
            pass
        n += 1
    return n


def _month_of(path: Path) -> str:
    """按文件内容里的 created_at 取月份；取不到就用修改时间。"""
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        ca = str(d.get("created_at", ""))
        if len(ca) >= 7 and ca[4] == "-":
            return ca[:7]
    except Exception:
        pass
    import time
    return time.strftime("%Y-%m", time.localtime(path.stat().st_mtime))


def _migrate_dir(d: Path) -> int:
    n = 0
    if not d.exists():
        return 0
    for p in sorted(d.glob("*.json")):
        m = _month_of(p)
        target = d / m
        target.mkdir(parents=True, exist_ok=True)
        dest = target / p.name
        if dest.exists():
            p.unlink()
            continue
        shutil.move(str(p), str(dest))
        n += 1
    return n


def main() -> int:
    memories = ROOT / "memories"
    channel = ROOT / "hint_channel"
    stats = {
        "episodes": migrate_episodes(memories),
        "hints": sum(_migrate_dir(d) for d in sorted(memories.glob("hints/*")) if d.is_dir()),
        "inbox": sum(_migrate_dir(d) for d in sorted(channel.glob("inbox_*")) if d.is_dir()),
    }
    # 旧索引载体：删掉即可，新的 SQLite 库由 sync_all 重建
    legacy = 0
    idx = memories / "index"
    if idx.exists():
        for p in list(idx.glob("*.vec.npy")) + list(idx.glob("*.meta.json")):
            try:
                p.unlink()
                legacy += 1
            except OSError:
                pass
    stats["legacy_index_removed"] = legacy
    print("迁移完成:", json.dumps(stats, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
