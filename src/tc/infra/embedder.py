"""嵌入器。

两个实现：
    HashEmbedder  —— 确定性哈希嵌入，零依赖、零下载。用于跑通管道与自动化测试，
                      语义很弱，但分片、增量、检索、隔离这条链路是真的。
    OnnxEmbedder  —— bge-small-zh-v1.5（ONNX，CPU）。语义可用，
                      但需要先下载权重（tools/fetch_embedder）。

嵌入永远本地，不走远端 API：记忆片段会被送去向量化，
走远端等于把私密内容发给第三方，而且每次检索都要出网（4.4.7）。
"""

from __future__ import annotations

import hashlib
import math
from pathlib import Path
from typing import Protocol, Sequence

import numpy as np


class Embedder(Protocol):
    name: str
    model_sha256: str
    dim: int

    def encode(self, texts: Sequence[str]) -> np.ndarray: ...


class HashEmbedder:
    """确定性哈希嵌入。同一段文本永远得到同一个向量。"""

    def __init__(self, dim: int = 512) -> None:
        self.dim = dim
        self.name = "hash-512"
        self.model_sha256 = "builtin-hash"

    def encode(self, texts: Sequence[str]) -> np.ndarray:
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, t in enumerate(texts):
            vec = np.zeros(self.dim, dtype=np.float32)
            for token in _tokens(t):
                h = hashlib.sha256(token.encode("utf-8")).digest()
                for j in range(self.dim):
                    vec[j] += (h[j % len(h)] / 255.0) - 0.5
            norm = float(np.linalg.norm(vec))
            if norm > 0:
                vec /= norm
            out[i] = vec
        return out


class OnnxEmbedder:
    """bge-small-zh-v1.5（ONNX / CPU）。需要权重已下载。"""

    def __init__(self, model_dir: Path) -> None:
        try:
            import onnxruntime as ort  # noqa: F401
            from tokenizers import Tokenizer  # noqa: F401
        except ImportError as e:  # pragma: no cover
            raise RuntimeError(
                "缺少 onnxruntime / tokenizers，请先 pip install onnxruntime tokenizers，"
                "并运行 python -m tc.tools.fetch_embedder 下载权重") from e
        self.model_dir = Path(model_dir)
        self.name = "bge-small-zh-v1.5"
        self.dim = 512
        self.model_sha256 = _sha256_file(self.model_dir / "model.onnx")
        import onnxruntime as ort
        from tokenizers import Tokenizer
        self._ort = ort.InferenceSession(str(self.model_dir / "model.onnx"),
                                        providers=["CPUExecutionProvider"])
        self._tok = Tokenizer.from_file(str(self.model_dir / "tokenizer.json"))
        self._tok.enable_padding(length=None, pad_id=0, pad_token="[PAD]")
        self._tok.enable_truncation(max_length=512)

    def encode(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        enc = self._tok.encode_batch(list(texts))
        ids = np.array([e.ids for e in enc], dtype=np.int64)
        mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
        feed = {"input_ids": ids, "attention_mask": mask}
        # 要看**全部**输入的名字，不是第一个——
        # bge 的 ONNX 导出里 token_type_ids 不是第一个输入，
        # 只看 [0].name 会漏判，然后 onnxruntime 直接抛
        # "Required inputs (['token_type_ids']) are missing"。
        if "token_type_ids" in {i.name for i in self._ort.get_inputs()}:
            feed["token_type_ids"] = np.zeros_like(ids)
        out = self._ort.run(None, feed)[0]
        # CLS pooling
        vecs = out[:, 0, :].astype(np.float32)
        norms = np.linalg.norm(vecs, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return (vecs / norms).astype(np.float32)


def _tokens(text: str) -> list[str]:
    """字符 2-gram + 数字，作为哈希嵌入的最小特征单位。"""
    s = "".join(text.split())
    grams = [s[i:i + 2] for i in range(max(len(s) - 1, 0))]
    grams.extend(ch for ch in s if ch.isdigit())
    return grams or [s or "_"]


def _sha256_file(path: Path) -> str:
    if not Path(path).exists():
        return "unknown"
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def load_embedder(cfg) -> Embedder:
    """按配置选择嵌入器；ONNX 不可用时退回哈希嵌入并说明原因。

    模型路径按**项目根**解析，不按当前工作目录——
    否则换个目录启动就找不到模型，静默退回哈希嵌入，
    检索质量悄悄掉一个档（实测：同义词的召回直接归零）。
    """
    kind = getattr(cfg.embedder, "kind", "hash")
    if kind == "onnx":
        model_path = Path(cfg.embedder.model_path)
        if not model_path.is_absolute():
            model_path = Path(getattr(cfg, "root", Path.cwd())) / model_path
        try:
            return OnnxEmbedder(model_path)
        except Exception as e:
            print(f"[warn] ONNX 嵌入器不可用（{e}），退回 HashEmbedder；"
                  f"检索语义会很弱，仅用于跑通管道。"
                  f"（模型路径 {model_path}）")
    return HashEmbedder(dim=getattr(cfg.embedder, "dim", 512))
