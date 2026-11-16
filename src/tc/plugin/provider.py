# -*- coding: utf-8 -*-
"""插件层：模型端点。

设计约束（每一条都是为了能塞进别人的项目里）：
    1. 不读 config.toml——那个是本项目的布局，不是插件的。
    2. 不读 .env、不改 os.environ——宿主项目有自己的密钥管理，
       插件擅自改环境变量会污染宿主。
    3. 不探测本地模型——探测要发一次网络请求，嵌进别人的启动流程里
       会平白多出几秒。
    端点一律由宿主显式给过来。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..llm.providers.base import OllamaTarget, OpenAICompatibleTarget, Target


class ProviderError(RuntimeError):
    """端点配置有问题。"""


@dataclass
class Provider:
    """一个模型端点的完整描述。

    kind:
        "openai_compatible"  绝大多数厂商（MiniMax / DeepSeek / GPT / Kimi …）
        "ollama"             本地 Ollama

    supports_json_schema:
        端点是否真的支持 response_format。
        实测 MiniMax 会**忽略**这个参数（给 json_schema 也返回散文），
        所以默认关掉，让通道走 function calling + 行式兜底。
        GPT / DeepSeek 这类真正支持的可以打开，省一次重试。

    is_local:
        决定隐私闸门。远端端点收到含私密层的上下文会被直接拒绝——
        这条不能由宿主随手关掉，它不是配置项，是红线。
    """

    base_url: str
    model: str
    api_key: str = ""
    kind: str = "openai_compatible"
    timeout_s: float = 90.0
    max_output_tokens: int = 2400
    supports_json_schema: bool = False
    is_local: bool = False
    headers: dict[str, str] = field(default_factory=dict)

    def build(self) -> Target:
        """造出可调用的 Target。"""
        if self.kind == "ollama":
            return OllamaTarget(self.base_url, self.model,
                                timeout_s=self.timeout_s,
                                supports_json_schema=self.supports_json_schema)
        if not self.api_key:
            raise ProviderError(
                "远端端点缺 api_key。请显式传入——插件不读环境变量，"
                "避免和宿主自己的密钥管理打架。")
        return OpenAICompatibleTarget(
            self.base_url, self.model, self.api_key,
            timeout_s=self.timeout_s,
            max_output_tokens=self.max_output_tokens,
            supports_json_schema=self.supports_json_schema,
            extra_headers=dict(self.headers))


def openai_compatible(base_url: str, model: str, api_key: str,
                      **kw: Any) -> Provider:
    """任意 OpenAI 兼容端点。"""
    kw.setdefault("is_local", False)
    return Provider(base_url=base_url, model=model, api_key=api_key,
                    kind="openai_compatible", **kw)


def ollama(base_url: str = "http://127.0.0.1:11434",
           model: str = "qwen2.5:3b", **kw: Any) -> Provider:
    """本地 Ollama。"""
    kw.setdefault("is_local", True)
    return Provider(base_url=base_url, model=model, kind="ollama", **kw)
