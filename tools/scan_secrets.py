# -*- coding: utf-8 -*-
"""tools/scan_secrets.py：提交前的凭证扫描。

参照市面上的成熟做法（Gitleaks / detect-secrets / TruffleHog），
但**零依赖**——只用标准库，跟本项目其他地方一致。

三件事：
    1. **已知格式**——各家 API Key 的固定前缀与长度（高置信，报 ERROR）
    2. **高熵字符串**——没被收录的格式靠它兜底；
       熵不够就放过，避免把哈希、base64 图片当成密钥
    3. **形状**——连接串、授权头、私钥块

用法：
    python tools/scan_secrets.py            # 工作区 + git 历史
    python tools/scan_secrets.py --staged   # 只扫「即将提交的内容」
    python tools/scan_secrets.py --no-history

退出码：发现 ERROR 返回 1（可以挂进 pre-commit 与 CI）。
"""
from __future__ import annotations

import argparse
import math
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.stdout.reconfigure(encoding="utf-8")

# ---------------------------------------------------------------- 规则

# (名字, 正则, 置信度)
#   ERROR = 一眼就是凭证
#   WARN  = 形状可疑但可能是别的东西（需要人看一眼）
RULES: list[tuple[str, re.Pattern, str]] = [
    # ---- 模型厂商 ----
    ("OpenAI/Anthropic 风格 key", re.compile(r"\b(?:sk|rk)-[A-Za-z0-9_-]{20,}\b"), "ERROR"),
    ("DeepSeek key", re.compile(r"\bsk-[a-f0-9]{32}\b"), "ERROR"),
    ("通义千问 key", re.compile(r"\bsk-[a-f0-9]{32}\b"), "ERROR"),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"), "ERROR"),
    ("HuggingFace token", re.compile(r"\bhf_[A-Za-z0-9]{34,}\b"), "ERROR"),
    ("Replicate token", re.compile(r"\br8_[A-Za-z0-9]{37}\b"), "ERROR"),

    # ---- 代码托管 ----
    ("GitHub token", re.compile(
        r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,}\b"), "ERROR"),
    ("GitHub fine-grained PAT", re.compile(
        r"\bgithub_pat_[A-Za-z0-9_]{50,}\b"), "ERROR"),

    # ---- 云厂商 ----
    ("AWS Access Key ID", re.compile(r"\b(?:AKIA|ASIA|ABIA|ACCA)[0-9A-Z]{16}\b"), "ERROR"),
    ("腾讯云 SecretId", re.compile(r"\bAKID[A-Za-z0-9]{30,36}\b"), "ERROR"),
    ("阿里云 AccessKey", re.compile(r"\bLTAI[A-Za-z0-9]{12,20}\b"), "ERROR"),
    ("百度云 AK", re.compile(r"\b(?:BAIDU|BCE)[A-Za-z0-9]{20,}\b"), "WARN"),

    # ---- 第三方服务 ----
    ("Slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"), "ERROR"),
    ("Slack webhook", re.compile(
        r"https://hooks\.slack\.com/services/T[A-Za-z0-9]+/B[A-Za-z0-9]+/[A-Za-z0-9]+"), "ERROR"),
    ("Stripe key", re.compile(r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}\b"), "ERROR"),
    ("SendGrid key", re.compile(r"\bSG\.[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\b"), "ERROR"),
    ("npm token", re.compile(r"\bnpm_[A-Za-z0-9]{36}\b"), "ERROR"),
    ("PyPI token", re.compile(r"\bpypi-AgEIcHlwaS5vcmc[A-Za-z0-9_-]{50,}\b"), "ERROR"),

    # ---- 形状（可能误报，标 WARN）----
    ("Bearer 授权头", re.compile(r"\bBearer\s+[A-Za-z0-9._~+/-]{24,}={0,2}\b"), "ERROR"),
    ("Token 授权头", re.compile(r"\bToken:\s*[A-Za-z0-9+/=]{24,}\b"), "ERROR"),
    ("私钥块", re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"), "ERROR"),
    ("带口令的连接串", re.compile(
        r"\b(?:postgres|postgresql|mysql|mongodb(?:\+srv)?|redis|amqp|ftp)://[^\s:/@]+:[^\s:/@]{3,}@"), "ERROR"),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"), "WARN"),
]

# 配置里这些字段名后面的值，一律当凭证看。
# 理由：「它不叫 .env 所以应该没事」是最常见的误判。
SECRET_FIELD = re.compile(
    r"""(?ix)
    \b(?P<key>api[_-]?key|apikey|secret[_-]?key|secret|token|access[_-]?key|
         access[_-]?key[_-]?id|client[_-]?secret|password|passwd|pwd|
         private[_-]?key|auth|credential[s]?|session[_-]?key)
    \b\s*[:=]\s*
    (?P<val>["']?)(?P<value>[^\s"',}\]]{12,})(?P=val)
    """)

# 明显是占位符的值——放行。
PLACEHOLDER = re.compile(
    r"""(?ix)
    ^(?:|x{3,}|y{3,}|z{3,}|n/?a|none|null|nil|true|false|0|1|
       your[_-].*|my[_-].*|example.*|sample.*|test.*|dummy.*|fake.*|
       placeholder|changeme|change[_-]?me|replace[_-]?me|insert[_-].*|
       todo|fixme|\.\.\.|<.*>|\{\{.*\}\}|\$\{.*\}|%.*%|\{.*\})$
    """)

# 高熵检测的阈值
ENTROPY_MIN = 3.4
ENTROPY_LEN_MIN = 24
# 常见 base64 字母表（去掉之后熵会降）
B64_ALPHABET = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=")

# 路径级白名单：只放**根本不是源码**的东西。
#
# 为什么不整目录放行（比如整个 docs/、整个 tests/）：
#     那样等于在最容易漏的地方开了个洞——
#     文档里粘了真 key、测试里写了真 key，都扫不出来。
#     Gitleaks 的做法也是「路径 + 内容」两条一起用。
ALLOWLIST: list[tuple[str, re.Pattern]] = [
    # 本机密钥与私密内容（不是源码，扫了也是噪音）
    ("本机环境变量", re.compile(r"^\.env")),
    ("DPAPI 保管库", re.compile(r"^state/keyring\.bin$")),
    ("私密内容目录", re.compile(r"^(memories|state|logs|hint_channel|pools)/")),
    ("设计工具插件", re.compile(r"^dsh-plugins/")),
    # 扫描器自己（规则里全是正则示例）
    ("扫描器自身", re.compile(r"^tools/scan_secrets\.py$")),
    # 扫描器的测试样本——里面**故意**放了像密钥的字符串，
    # 否则这条工具自己的测试就会被它自己报出来。
    ("扫描器的测试样本", re.compile(r"^tests/test_scan_secrets\.py$")),
    # 二进制
    ("二进制文件", re.compile(r"\.(png|jpg|jpeg|gif|webp|ico|woff2?|ttf|"
                              r"pdf|docx|xlsx|pptx|zip|gz|sqlite|onnx|bin)$")),
]

# 内容级白名单：**确切知道是假的**那些值。
#
# 写成「完整的字符串」，不做前缀匹配——
# 前缀匹配会把真的 key 也放过去（sk-xxx 是假的，sk-xxx...后面接真值呢）。
ALLOWED_CONTENT: set[str] = {
    "sk-xxxx",
    "sk-your-key-here",
    "Bearer <token>",
    "Token: <token>",
}

# 连接串的假值**前缀**。
#
# 为什么用前缀而不用精确匹配：
#     规则匹配到的是「scheme://user:pass@」这一段，
#     后面跟的 host/端口各不相同（文档里写法也不统一），
#     精确匹配根本对不上。而 `user:pass` 这种
#     **一眼就是占位符**的组合，放行是安全的。
ALLOWED_PREFIX: tuple[str, ...] = (
    "postgres://user:pass@",
    "postgresql://user:pass@",
    "mysql://user:pass@",
    "mongodb://user:pass@",
    "mongodb+srv://user:pass@",
    "redis://user:pass@",
    "amqp://user:pass@",
    "ftp://user:pass@",
    "sqlite://user:pass@",
)

# 测试里的假 key：只要**明显是假的**就放行。
# 判据是「里面有 test/fake/dummy/example/xxx 之类」——
# 真 key 不会有这些词。
FAKE_MARKER = re.compile(
    r"(?i)(test|fake|dummy|example|placeholder|sample|mock|stub|xxx+|"
    r"your[_-]?|my[_-]?|changeme|notreal|invalid)")


def is_fake(value: str) -> bool:
    """这个值是不是明显假的。"""
    v = value.strip()
    if v in ALLOWED_CONTENT:
        return True
    if any(v.startswith(prefix) for prefix in ALLOWED_PREFIX):
        return True
    if PLACEHOLDER.match(v):
        return True
    return bool(FAKE_MARKER.search(v))

TEXT_SUFFIXES = {
    ".py", ".md", ".txt", ".toml", ".json", ".yml", ".yaml", ".cfg", ".ini",
    ".env", ".sh", ".ps1", ".js", ".ts", ".tsx", ".jsx", ".html", ".css",
    ".sql", ".gitignore", ".gitattributes", "",
}


def allowlisted(rel: str) -> bool:
    for _why, rx in ALLOWLIST:
        if rx.search(rel):
            return True
    return False


def shannon(s: str) -> float:
    """香农熵（bit/字符）。"""
    if not s:
        return 0.0
    freq: dict[str, int] = {}
    for ch in s:
        freq[ch] = freq.get(ch, 0) + 1
    n = len(s)
    return -sum((c / n) * math.log2(c / n) for c in freq.values())


def looks_random(s: str) -> bool:
    """像不像随机密钥。"""
    if len(s) < ENTROPY_LEN_MIN:
        return False
    if PLACEHOLDER.match(s):
        return False
    if is_fake(s):
        return False
    if not any(ch.isdigit() for ch in s):
        return False           # 全字母的多半是英文单词/标识符
    if not any(ch.isalpha() for ch in s):
        return False
    if re.fullmatch(r"[0-9a-fA-F]+", s):
        # 十六进制：熵天然低（16 个字符），但长度够长也当可疑
        return len(s) >= 32
    stripped = set(s) & B64_ALPHABET
    if len(stripped) < 12:
        return False
    return shannon(s) >= ENTROPY_MIN


def scan_text(text: str, rel: str) -> list[tuple[str, str, str]]:
    """扫一段文本，返回 [(规则名, 置信度, 片段)]。"""
    out: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for name, rx, level in RULES:
        for m in rx.finditer(text):
            frag = m.group(0)
            if frag in seen:
                continue
            # 排除明显是占位符的
            core = re.sub(r"^(?:Bearer|Token)\s+", "", frag).strip()
            if is_fake(core):
                continue
            seen.add(frag)
            out.append((name, level, frag[:48]))
    # 配置里的敏感字段
    for m in SECRET_FIELD.finditer(text):
        value = m.group("value").strip()
        if not value or is_fake(value):
            continue
        if value.lower() in ("none", "null", "true", "false"):
            continue
        # 看起来像变量引用而不是真值
        if value.startswith(("$", "{", "<")) or value.endswith("}"):
            continue
        if len(value) < 12:
            continue
        # 有可能只是普通描述文字——用熵筛一下
        if not looks_random(value) and not re.fullmatch(r"[A-Za-z0-9+/=_-]{16,}", value):
            continue
        frag = f'{m.group("key")}={value[:24]}'
        if frag in seen:
            continue
        seen.add(frag)
        out.append((f'敏感字段 "{m.group("key")}"', "ERROR", frag))
    return out


def iter_workspace_files() -> list[tuple[str, str]]:
    """(相对路径, 内容)。遵守 .gitignore。"""
    import fnmatch
    ignores: list[str] = []
    gi = ROOT / ".gitignore"
    if gi.exists():
        for line in gi.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            ignores.append(line)

    out: list[tuple[str, str]] = []
    for p in ROOT.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(ROOT).as_posix()
        parts = Path(rel).parts
        # 依赖目录要**整条路径**都跳掉，不能只看第一段——
        #   否则 account-service/node_modules/... 会被扫进去，
        #   第三方类型定义里的 "token"/"credentials" 全是误报。
        if any(part in (".git", "node_modules", "__pycache__",
                        ".tmp_tests", "_tmp_run", ".venv", "dist")
               for part in parts):
            continue
        if any(fnmatch.fnmatch(rel, pat) or rel.startswith(pat.rstrip("/") + "/")
               for pat in ignores if not pat.startswith("!")):
            continue
        if p.suffix.lower() not in TEXT_SUFFIXES and p.name != ".gitignore":
            continue
        try:
            if p.stat().st_size > 4 * 1024 * 1024:
                continue
            out.append((rel, p.read_text(encoding="utf-8", errors="replace")))
        except OSError:
            continue
    return out


def scan_staged() -> list[tuple[str, str, str, str]]:
    """扫暂存区（即将提交的内容）。"""
    try:
        names = subprocess.run(
            ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
            capture_output=True, text=True, encoding="utf-8",
            cwd=str(ROOT), errors="replace").stdout.split()
    except Exception:
        return []
    out: list[tuple[str, str, str, str]] = []
    for name in names:
        rel = name.replace("\\", "/")
        if allowlisted(rel):
            continue
        try:
            blob = subprocess.run(
                ["git", "show", f":{name}"], capture_output=True,
                cwd=str(ROOT)).stdout.decode("utf-8", "replace")
        except Exception:
            continue
        for rule, level, frag in scan_text(blob, rel):
            out.append((rel, rule, level, frag))
    return out


def scan_history() -> list[tuple[str, str, str, str]]:
    """扫 git 历史补丁。"""
    try:
        blob = subprocess.run(
            ["git", "log", "-p", "--all"], capture_output=True, text=True,
            encoding="utf-8", cwd=str(ROOT), errors="replace").stdout
    except Exception:
        return []
    out: list[tuple[str, str, str, str]] = []
    for rule, level, frag in scan_text(blob, "<git 历史>"):
        out.append(("<git 历史>", rule, level, frag))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="scan_secrets")
    ap.add_argument("--staged", action="store_true",
                    help="只扫暂存区（提交前检查用）")
    ap.add_argument("--no-history", action="store_true",
                    help="不扫 git 历史")
    ap.add_argument("--warn-as-error", action="store_true",
                    help="WARN 也算失败")
    args = ap.parse_args(argv)

    findings: list[tuple[str, str, str, str]] = []

    if args.staged:
        findings += scan_staged()
        where = "暂存区"
    else:
        for rel, text in iter_workspace_files():
            if allowlisted(rel):
                continue
            for rule, level, frag in scan_text(text, rel):
                findings.append((rel, rule, level, frag))
        where = "工作区"
        if not args.no_history:
            findings += scan_history()

    errors = [f for f in findings if f[2] == "ERROR"]
    warns = [f for f in findings if f[2] == "WARN"]

    print(f"凭证扫描（{where}）")
    print(f"  ERROR {len(errors)} 条 · WARN {len(warns)} 条")
    if findings:
        print()
        for rel, rule, level, frag in findings:
            mark = "✗" if level == "ERROR" else "!"
            print(f"  {mark} [{level}] {rel}")
            print(f"      {rule}: {frag}...")
        print()
        if errors:
            print("发现疑似凭证。**处理办法见 docs/secret-handling.md**")
            print("  1. 先去供应商后台把这把 key 作废（这是唯一能止血的动作）")
            print("  2. 重新签发，写进 DPAPI 保管库（tools/set_key.py）")
            print("  3. 若已提交过，清历史 + 强推（见文档第四节）")
    else:
        print("  没有发现明文凭证 ✓")

    if errors or (args.warn_as_error and warns):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
