# -*- coding: utf-8 -*-
"""把私密层收敛成**唯一一个**：memories/private/。

**为什么只有一个**
    A 和 B 各跑在**各自本机**上。每一台机器的 memories/ 里
    只有本机用户自己的私密数据——不存在「同一台机器上放两个人的私密内容」。
    所以私密层在磁盘上就是一个目录：``memories/private/``。

    A / B 退回到「身份」的角色，只出现在：
        - 上下文里的 ctx.user
        - 记忆条目 front matter 里的 owner
        - 提示的收发方（to_user / from_user）

**幂等**：已迁过的不会再动，可以反复跑。

迁这些：
    memories/p_A/                    -> memories/private/
    memories/p_B/                    -> memories/private/
    memories/private/A/              -> memories/private/
    memories/private/B/              -> memories/private/
    memories/episodes/p_A|p_B|private/A|B/ -> memories/episodes/private/
    memories/impressions/...         -> memories/impressions/private/
    memories/media/...               -> memories/media/private/
    memories/observations/...        -> memories/observations/private/

**提示池单独处理**：memories/hints/<收件方>/
    提示是「我写给对方的话」，它不属于私密层——
    放进 private/ 会让人误读成「这台机器上还有对方的东西」。
    旧的 private/<owner>/ 收件方目录会被拆回 <收件方>/。
"""
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(r"E:\PersonalProgram\第三把椅子")

sys.path.insert(0, str(ROOT / "src"))
from tc.infra.atomicio import atomic_write_json  # noqa: E402

# (源目录相对 memories/, 目标目录相对 memories/)
MOVES = [
    ("p_A", "private"),
    ("p_B", "private"),
    ("private/A", "private"),
    ("private/B", "private"),
    ("episodes/p_A", "episodes/private"),
    ("episodes/p_B", "episodes/private"),
    ("episodes/private/A", "episodes/private"),
    ("episodes/private/B", "episodes/private"),
    ("impressions/p_A", "impressions/private"),
    ("impressions/p_B", "impressions/private"),
    ("impressions/private/A", "impressions/private"),
    ("impressions/private/B", "impressions/private"),
    ("observations/p_A", "observations/private"),
    ("observations/p_B", "observations/private"),
    ("observations/private/A", "observations/private"),
    ("observations/private/B", "observations/private"),
    ("media/p_A", "media/private"),
    ("media/p_B", "media/private"),
    ("media/private/A", "media/private"),
    ("media/private/B", "media/private"),
]

# 提示池：旧的 private/<owner>/ 里的提示，按**收件方**重新落位。
# owner 是发件方（我），收件方记在 to_scope 里（"p_B" -> "B"）。
HINT_FROM_PRIVATE = ["hints/private/A", "hints/private/B"]


def merge_into(src: Path, dst: Path) -> int:
    """把 src 里的东西并进 dst。同名文件不覆盖（保留目标的）。"""
    if not src.exists():
        return 0
    dst.mkdir(parents=True, exist_ok=True)
    n = 0
    for item in sorted(src.iterdir()):
        target = dst / item.name
        if target.exists():
            continue
        shutil.move(str(item), str(target))
        n += 1
    return n


def _user_name(value: object) -> str:
    """旧的 scope 拼法（"p_A"）还原成人名（"A"）。"""
    t = str(value or "").strip()
    if t.startswith("p_") and len(t) == 3:
        return t[2]
    return t


def migrate_hints(memories: Path, stats: dict) -> None:
    """提示池：从 hints/private/<收件方>/ 拆回 hints/<收件方>/，并改字段名。

    为什么单独处理：
        提示是**发给对方**的，它不属于私密层。
        旧布局把收件方塞在 private/ 下面，看着像「对方的私密层」。
    """
    for rel in HINT_FROM_PRIVATE:
        src = memories / rel
        if not src.exists():
            continue
        peer = src.name                      # A 或 B
        dst = memories / "hints" / peer
        moved = merge_into(src, dst)
        if moved:
            stats[f"{rel} -> hints/{peer}"] = moved
        try:
            if not any(src.iterdir()):
                src.rmdir()
        except OSError:
            pass

    # 字段改名：to_scope / from_scope -> to_user / from_user
    renamed = 0
    for f in (memories / "hints").rglob("*.json"):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if "to_scope" not in d and "from_scope" not in d:
            continue
        d["to_user"] = _user_name(d.pop("to_scope", "") or d.get("to_user", ""))
        d["from_user"] = _user_name(d.pop("from_scope", "") or d.get("from_user", ""))
        try:
            atomic_write_json(f, d)
            renamed += 1
        except Exception:
            pass
    if renamed:
        stats["提示字段改名"] = renamed

    # 清掉空的 hints/private/
    old_private = memories / "hints" / "private"
    if old_private.exists():
        for sub in sorted(old_private.iterdir()):
            try:
                if not any(sub.iterdir()):
                    sub.rmdir()
            except OSError:
                pass
        try:
            if not any(old_private.iterdir()):
                old_private.rmdir()
        except OSError:
            pass


def main() -> int:
    memories = ROOT / "memories"
    stats = {}
    for rel_src, rel_dst in MOVES:
        src = memories / rel_src
        dst = memories / rel_dst
        if not src.exists():
            continue
        moved = merge_into(src, dst)
        # 源目录空了才删（里面可能还有别的没迁走的）
        try:
            if not any(src.iterdir()):
                src.rmdir()
        except OSError:
            pass
        if moved:
            stats[f"{rel_src} -> {rel_dst}"] = moved
    migrate_hints(memories, stats)

    # 索引库按**层**分文件了：旧的 p_A.sqlite / p_B.sqlite 作废，
    # 新的 private.sqlite 由 sync() 重建。
    idx = memories / "index"
    for old_db in ("p_A.sqlite", "p_B.sqlite"):
        f = idx / old_db
        if f.exists():
            try:
                f.unlink()
                stats[f"index/{old_db}（作废，由 private.sqlite 取代）"] = 1
            except OSError:
                pass

    print("迁移完成：")
    for k, v in stats.items():
        print(f"  {k}: {v} 项")
    if not stats:
        print("  （没有需要迁的）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
