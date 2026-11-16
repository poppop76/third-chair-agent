"""初始化项目目录。

幂等：重复运行不会覆盖已有的记忆与配置。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

DEFAULT_CONFIG = """# 第三把椅子 · 配置
# 说明见立项书附录 B。密钥只从环境变量读，不写在这里。

[app]
mode = "chat"
user = "A"

[llm]
base_url = "http://127.0.0.1:11434"
model = "qwen2.5:3b"
num_ctx = 8192
temperature = 0.35
timeout_s = 30
keep_alive = "10m"

[llm_remote]
enabled = true
provider = "openai_compatible"
base_url = "https://api.minimaxi.com/v1"
model = "MiniMax-M2.7-highspeed"
api_key_env = "TC_REMOTE_API_KEY"   # 密钥只从环境变量或 .env 读
timeout_s = 30
max_output_tokens = 2000            # 推理模型的思维链也占这个额度
zero_retention = false              # 待向 MiniMax 确认其留存策略
supports_json_schema = false        # 实测：不支持 response_format，走行式协议

[embedder]
kind = "hash"            # hash（零依赖，语义弱）| onnx（bge-small-zh-v1.5，需先下载权重）
model_path = "models/embedder"
model_name = "bge-small-zh-v1.5"
dim = 512

[memory]
root = "memories"
format_version = 2
top_k = 8
cosine_floor = 0.35
hybrid_cos = 0.6
hybrid_kw = 0.25
type_prior = 0.15
max_entries_per_scope = 3000
consolidate_ratio = 0.8

[proactive]
tick_seconds = 60
base_rate_per_min = 0.5
initial_threshold = 30
min_threshold = 20
max_threshold = 100
quiet_threshold_delta = 25
idle_decay_per_day = 5
topic_pressure = 8
interaction_damp = 0.4
min_interval_hours = 6
partner_inactive_days = 14

[budget]
daily_remote_calls = 50
monthly_usd = 20
on_exceed = "degrade_to_local"

[logging]
dir = "logs"
retention_days = 14
enabled = true

[paths]
memories = "memories"
state = "state"
logs = "logs"
"""


def init_home(root: Path, *, write_config: bool = True) -> dict:
    made = []
    for d in ("memories/shared", "memories/p_A", "memories/p_B", "memories/.locks",
              "memories/.mediation", "memories/index", "state/users", "logs",
              "pools", "prompts", "bench"):
        p = root / d
        if not p.exists():
            p.mkdir(parents=True, exist_ok=True)
            made.append(d)
    cfg = root / "config.toml"
    if write_config and not cfg.exists():
        cfg.write_text(DEFAULT_CONFIG, encoding="utf-8")
        made.append("config.toml")
    pool = root / "pools" / "general.json"
    if not pool.exists():
        pool.write_text("[]\n", encoding="utf-8")
        made.append("pools/general.json")
    return {"created": made, "root": str(root)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="tc.tools.init_home")
    ap.add_argument("--root", default=".")
    args = ap.parse_args(argv)
    info = init_home(Path(args.root).resolve())
    print(f"项目根目录：{info['root']}")
    if info["created"]:
        print("已创建：" + "、".join(info["created"]))
    else:
        print("目录已就绪，无需改动")
    return 0


if __name__ == "__main__":
    sys.exit(main())
