# -*- coding: utf-8 -*-
"""供应商注册表：模型供应商 + 地图供应商。

## 为什么要有这个模块

之前「模型与 API」只有一个端点地址 + 一个模型名 + 一把 Key。
这在只有一家厂商的时候够用，但一旦要支持「好几家都配上、随手切」，
就会立刻撞到三个问题：

1. **切换要重新填 Key。** 一家一把 Key，多家就是多把 Key，
   而 Key 不能明文躺在配置里（那是用户的钱）。
2. **模型名要手打。** 每家的模型名都不一样（`deepseek-chat` /
   `gpt-4o-mini` / `moonshot-v1-8k`），用户得查文档。
   能列出来就不该让他手打。
3. **地图 key 也一样。** 而且地图这边还多一层：同一家要**两把**
   key（定位 SDK 一把、Web 服务一把），「服务平台」类型不同，
   拿错会回 INVALID_USER_KEY。

所以这里把「供应商」做成**一等公民**：

    供应商 = 地址 + 状态 + 若干模型 + （模型侧）一把 Key

## 存哪

    state/providers.json   地址、开关、顺序、模型清单（**不含 Key**）
    保管库                 Key，名字是 `model:<id>` / `map:<id>:<slot>`

为什么分开：地址不是秘密，随时可以显示；Key 是秘密，只进保管库。
这条规矩跟模型端点那边一样（见 facade.model_endpoint_status 的说明）。

## 为什么要「内置清单」

地址、默认模型名这些**是厂商的公开信息**，不是用户的秘密。
把它们内置在代码里，好处是：

  - 不用联网就能显示完整列表（离线可用）；
  - 新用户不用先去官网注册才知道有哪几家；
  - 用户填的只是 Key，其余都是选。

用户可以改地址（改了就存成自定义项），也可以整个删掉。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from ..infra.atomicio import atomic_write_json
from ..infra.http import HttpError, TransportError, get_json

# --------------------------------------------------------------------------
# 内置清单
# --------------------------------------------------------------------------
#
# **协议假设**：这些地址都是 OpenAI 兼容协议
# （`POST {base}/chat/completions`、`GET {base}/models`）。
# 少数厂商（比如 Anthropic）原生协议不是这个形状，
# 但它们的 OpenAI 兼容入口/网关都是这个形状——所以照样能配。
#
# base_url 里带 `{base}` 的（Azure）说明「地址要用户自己改」，
# 因为资源名是每个账号独有的。

MODEL_CATALOG: list[dict[str, Any]] = [
    {
        "id": "openai",
        "name": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "models": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini", "o4-mini"],
        "note": "官方。gpt-4o-mini 便宜，日常够用。",
    },
    {
        "id": "anthropic",
        "name": "Anthropic（Claude）",
        "base_url": "https://api.anthropic.com/v1",
        "models": ["claude-sonnet-4-5", "claude-haiku-4-5", "claude-opus-4-1"],
        "note": "官方。原生协议不是 OpenAI 形状，需要支持 Claude 的兼容网关。",
    },
    {
        "id": "deepseek",
        "name": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "models": ["deepseek-chat", "deepseek-reasoner"],
        "note": "官方。便宜，中文好。",
    },
    {
        "id": "moonshot",
        "name": "月之暗面 Kimi",
        "base_url": "https://api.moonshot.cn/v1",
        "models": ["moonshot-v1-8k", "moonshot-v1-32k", "kimi-k2-0905-preview"],
        "note": "官方。长文本强。",
    },
    {
        "id": "zhipu",
        "name": "智谱 GLM",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "models": ["glm-4-flash", "glm-4-plus", "glm-4-air"],
        "note": "官方。有免费档。",
    },
    {
        "id": "qwen",
        "name": "阿里云百炼（通义千问）",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "models": ["qwen-plus", "qwen-turbo", "qwen-max"],
        "note": "官方。compatible-mode 是 OpenAI 兼容入口。",
    },
    {
        "id": "doubao",
        "name": "豆包（火山方舟）",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "models": ["doubao-pro-32k", "doubao-lite-32k"],
        "note": "官方。模型名要换成控制台给的「推理接入点 ID」。",
    },
    {
        "id": "minimax",
        "name": "MiniMax",
        "base_url": "https://api.minimax.chat/v1",
        "models": ["MiniMax-M2", "MiniMax-Text-01"],
        "note": "官方。",
    },
    {
        "id": "baichuan",
        "name": "百川智能",
        "base_url": "https://api.baichuan-ai.com/v1",
        "models": ["Baichuan4", "Baichuan4-Air"],
        "note": "官方。",
    },
    {
        "id": "tencent",
        "name": "腾讯混元",
        "base_url": "https://api.hunyuan.cloud.tencent.com/v1",
        "models": ["hunyuan-turbos-latest", "hunyuan-standard"],
        "note": "官方。",
    },
    {
        "id": "baidu",
        "name": "百度千帆",
        "base_url": "https://qianfan.baidubce.com/v2",
        "models": ["ernie-4.5-turbo-128k", "ernie-speed-8k"],
        "note": "官方。",
    },
    {
        "id": "iflytek",
        "name": "讯飞星火",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "models": ["spark-max", "spark-4.0-ultra"],
        "note": "官方。地址跟智谱同一家网关，注意别填错 key。",
    },
    {
        "id": "siliconflow",
        "name": "硅基流动 SiliconFlow",
        "base_url": "https://api.siliconflow.cn/v1",
        "models": ["Qwen/Qwen2.5-7B-Instruct", "deepseek-ai/DeepSeek-V3"],
        "note": "聚合站，一个 key 调很多开源模型。",
    },
    {
        "id": "groq",
        "name": "Groq",
        "base_url": "https://api.groq.com/openai/v1",
        "models": ["llama-3.3-70b-versatile", "llama-3.1-8b-instant"],
        "note": "聚合站。极快，有免费档。",
    },
    {
        "id": "mistral",
        "name": "Mistral",
        "base_url": "https://api.mistral.ai/v1",
        "models": ["mistral-small-latest", "mistral-large-latest"],
        "note": "官方。欧洲的。",
    },
    {
        "id": "xai",
        "name": "xAI（Grok）",
        "base_url": "https://api.x.ai/v1",
        "models": ["grok-4", "grok-3-mini"],
        "note": "官方。",
    },
    {
        "id": "openrouter",
        "name": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "models": ["anthropic/claude-sonnet-4.5", "google/gemini-2.5-pro"],
        "note": "聚合站。模型名带厂商前缀。",
    },
    {
        "id": "azure",
        "name": "Azure OpenAI",
        "base_url": "",
        "models": ["gpt-4o-mini", "gpt-4o"],
        "note": "官方。地址要填成 https://<资源名>.openai.azure.com/openai。",
    },
    {
        "id": "custom",
        "name": "自定义（中转站）",
        "base_url": "",
        "models": [],
        "note": "NewAPI / OneAPI 这类中转站填这里，地址自己写。",
    },
]

MAP_CATALOG: list[dict[str, Any]] = [
    {
        "id": "amap",
        "name": "高德地图",
        "slots": [
            {"slot": "android", "title": "Android 定位 SDK",
             "hint": "定位 SDK 用。打包时定的那把才生效。"},
            {"slot": "web", "title": "Web 服务",
             "hint": "算路、地理编码、找地点。"},
            {"slot": "js", "title": "Web 端(JS API)",
             "hint": "地图底图。"},
            {"slot": "js_security", "title": "JS 安全密钥",
             "optional": True,
             "hint": "2021 年后申请的 JS key 才需要。"},
        ],
        "note": "国内数据最全。",
    },
    {
        "id": "baidu",
        "name": "百度地图",
        "slots": [
            {"slot": "android", "title": "Android 定位 SDK",
             "hint": "定位 SDK 用。打包时定的那把才生效。"},
            {"slot": "web", "title": "Web 服务",
             "hint": "算路、地理编码、找地点。"},
            {"slot": "js", "title": "Web 端(JS API)",
             "hint": "地图底图。控制台里要配域名白名单。"},
        ],
        "note": "坐标系是 BD-09，采集层会自动换算。",
    },
    {
        "id": "tencent",
        "name": "腾讯地图",
        "slots": [
            {"slot": "android", "title": "Android 定位 SDK",
             "hint": "定位 SDK 用。打包时定的那把才生效。"},
            {"slot": "web", "title": "Web 服务",
             "hint": "算路、地理编码、找地点。"},
            {"slot": "js", "title": "Web 端(JS API)",
             "hint": "地图底图。控制台里要配域名白名单。"},
        ],
        "note": "一把 key 通吃，三个槽位填同一把也行。",
    },
]

# 地图 web 服务：地址模板 + 「拿它验一下 key 对不对」的探测地址。
#
# 每家的返回结构不一样，但「status != 0 就说明 key 有问题」这件事是通的。
MAP_WEB_PROBE: dict[str, dict[str, str]] = {
    "amap": {
        "base": "https://restapi.amap.com/v3/geocode/regeo",
        "query": "?location=116.397,39.909&key={key}",
    },
    "baidu": {
        "base": "https://api.map.baidu.com/reverse_geocoding/v3",
        "query": "?ak={key}&output=json&coord=gcj02&location=39.909,116.397",
    },
    "tencent": {
        "base": "https://apis.map.qq.com/ws/geocoder/v1",
        "query": "?key={key}&location=39.909,116.397",
    },
}


def _now_ms() -> int:
    return int(time.time() * 1000)


class ProviderError(ValueError):
    """用户填错了（不是服务端坏了）。上层据此回 400。"""


class ProviderRegistry:
    """供应商清单的读写。**不含 Key**——Key 在保管库里。"""

    FILE = "providers.json"

    def __init__(self, root: Path | None, state_dir: Path | None = None) -> None:
        self._root = Path(root) if root else None
        self._state_dir = Path(state_dir) if state_dir else (
            Path(root) / "state" if root else None)

    # ---------------- 文件 ----------------

    def _path(self) -> Path | None:
        if self._state_dir is None:
            return None
        return self._state_dir / self.FILE

    def _load(self) -> dict[str, Any]:
        p = self._path()
        if p is None or not p.exists():
            return {}
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save(self, data: dict[str, Any]) -> None:
        p = self._path()
        if p is None:
            raise ProviderError("这台设备没有可写的存储，存不了供应商配置")
        atomic_write_json(p, data)
        self._root = self._root  # 保持引用，别被 GC 掉（无操作，仅为可读性）

    # ---------------- 键 ----------------

    @staticmethod
    def key_service(kind: str, provider_id: str, slot: str = "") -> str:
        """保管库里的名字。

        形如 `model:deepseek` / `map:amap:web`。
        用冒号分隔——provider id 本身不含冒号。
        """
        base = f"{kind}:{provider_id}"
        return f"{base}:{slot}" if slot else base

    def _key(self, kind: str, provider_id: str, slot: str = "") -> str:
        from ..infra.keyring import load_key
        if self._root is None:
            return ""
        try:
            return load_key(self._root, self.key_service(kind, provider_id, slot)) or ""
        except Exception:
            return ""

    def key_for(self, kind: str, provider_id: str, slot: str = "") -> str:
        """取一把 Key（空串 = 没配）。"""
        return self._key(kind, provider_id, slot)

    def set_key(self, kind: str, provider_id: str, slot: str,
                value: str) -> dict[str, Any]:
        from ..infra.keyring import store_key
        if self._root is None:
            raise ProviderError("这台设备没有保管库，存不了 Key")
        value = (value or "").strip()
        if not value:
            raise ProviderError("Key 不能为空")
        store_key(self._root, self.key_service(kind, provider_id, slot),
                  value, quiet=True)
        return {"ok": True, "has_key": True}

    def delete_key(self, kind: str, provider_id: str, slot: str) -> dict[str, Any]:
        from ..infra.keyring import delete_key
        if self._root is None:
            return {"ok": False}
        ok = False
        try:
            ok = delete_key(self._root, self.key_service(kind, provider_id, slot))
        except Exception:
            ok = False
        return {"ok": True, "deleted": ok, "has_key": False}

    # ---------------- 读 ----------------

    def view(self) -> dict[str, Any]:
        """给界面看的完整清单。**永远不含 Key**（只有 has_key）。"""
        data = self._load()
        model = self._model_view(data.get("model"))
        maps = self._map_view(data.get("map"))
        return {"model": model, "map": maps}

    def _model_view(self, saved: Any) -> dict[str, Any]:
        saved = saved if isinstance(saved, dict) else {}
        saved_providers = saved.get("providers")
        saved_providers = saved_providers if isinstance(saved_providers, list) else []

        by_id: dict[str, dict[str, Any]] = {}
        for item in saved_providers:
            if isinstance(item, dict) and item.get("id"):
                by_id[str(item["id"])] = dict(item)

        providers: list[dict[str, Any]] = []
        for idx, cat in enumerate(MODEL_CATALOG):
            item = by_id.pop(cat["id"], {})
            providers.append(self._model_item(cat, item, idx))
        # 用户自己加的（不在内置清单里的）也要留着。
        for leftover in by_id.values():
            providers.append(self._model_item(
                {"id": leftover.get("id"), "name": leftover.get("name") or
                 str(leftover.get("id")), "base_url": "", "models": [],
                 "note": "自定义"},
                leftover, len(providers)))

        active = str(saved.get("active") or "")
        if not active:
            # 默认挑**配了 Key 的**那一家——没配 Key 的挑了也用不了，
            # 显示成「在用」会误导。
            active = next((p["id"] for p in providers
                           if p["enabled"] and p["has_key"]), "")
        return {"active": active, "providers": providers}

    def _model_item(self, cat: dict[str, Any], saved: dict[str, Any],
                    index: int = 0) -> dict[str, Any]:
        pid = str(saved.get("id") or cat.get("id") or "")
        # 模型清单：内置的默认值 + 用户加的。
        names: list[str] = []
        for m in (saved.get("models") or cat.get("models") or []):
            if isinstance(m, str):
                if m not in names:
                    names.append(m)
            elif isinstance(m, dict) and m.get("id"):
                if str(m["id"]) not in names:
                    names.append(str(m["id"]))
        disabled = {str(x) for x in (saved.get("disabled_models") or [])}
        return {
            "id": pid,
            "name": str(saved.get("name") or cat.get("name") or pid),
            "base_url": str(saved.get("base_url", cat.get("base_url") or "")),
            "note": str(cat.get("note") or ""),
            "enabled": bool(saved.get("enabled", True)),
            # 没存过顺序就按**内置清单的次序**排——
            # 不然所有厂商的 order 都是 0，排序按钮就没意义了。
            "order": int(saved.get("order", index) if "order" in saved else index),
            "models": [{"id": n, "enabled": n not in disabled} for n in names],
            "has_key": bool(self._key("model", pid)),
            "catalog": bool(saved) and str(saved.get("base_url", "")) != "" or pid in {
                c["id"] for c in MODEL_CATALOG},
        }

    def _map_view(self, saved: Any) -> dict[str, Any]:
        saved = saved if isinstance(saved, dict) else {}
        saved_providers = saved.get("providers")
        saved_providers = saved_providers if isinstance(saved_providers, list) else []
        by_id = {str(i.get("id")): dict(i) for i in saved_providers
                 if isinstance(i, dict) and i.get("id")}
        providers: list[dict[str, Any]] = []
        for idx, cat in enumerate(MAP_CATALOG):
            item = by_id.pop(cat["id"], {})
            providers.append({
                "id": cat["id"],
                "name": cat["name"],
                "note": cat.get("note", ""),
                "enabled": bool(item.get("enabled", True)),
                "order": int(item.get("order", idx) if "order" in item else idx),
                "slots": [
                    {
                        "slot": s["slot"],
                        "title": s["title"],
                        "hint": s["hint"],
                        "optional": bool(s.get("optional", False)),
                        "has_key": bool(self._key("map", cat["id"], s["slot"])),
                    }
                    for s in cat.get("slots", [])
                ],
            })
        active = str(saved.get("active") or "")
        if not active:
            active = next((p["id"] for p in providers
                           if p["enabled"] and any(s["has_key"] for s in p["slots"])), "")
        return {"active": active, "providers": providers}

    # ---------------- 写 ----------------

    def save_model(self, providers: list[dict[str, Any]],
                   active: str = "") -> dict[str, Any]:
        """存模型供应商清单。

        只存**用户改过的部分**：地址、开关、顺序、模型清单。
        内置的厂商名和说明不入库（那是代码里的常量，升级后自然更新）。
        """
        if not isinstance(providers, list):
            raise ProviderError("providers 必须是数组")
        out: list[dict[str, Any]] = []
        known = {c["id"]: c for c in MODEL_CATALOG}
        for idx, item in enumerate(providers):
            if not isinstance(item, dict):
                continue
            pid = str(item.get("id") or "").strip()
            if not pid:
                continue
            if not all(ch.isalnum() or ch in "-_" for ch in pid):
                raise ProviderError(f"供应商 id 不合法：{pid!r}")
            cat = known.get(pid)
            base_url = str(item.get("base_url", "")).strip().rstrip("/")
            if base_url and not base_url.startswith(("http://", "https://")):
                raise ProviderError(f"{pid} 的地址得是 http:// 或 https://")
            models: list[str] = []
            for m in item.get("models") or []:
                mid = m.get("id") if isinstance(m, dict) else m
                mid = str(mid or "").strip()
                if mid and mid not in models:
                    models.append(mid)
            disabled = [
                str(m.get("id")) for m in (item.get("models") or [])
                if isinstance(m, dict) and not m.get("enabled", True)
            ]
            out.append({
                "id": pid,
                "name": str(item.get("name") or (cat or {}).get("name") or pid),
                "base_url": base_url or (cat or {}).get("base_url", ""),
                "enabled": bool(item.get("enabled", True)),
                "order": int(item.get("order", idx) or 0),
                "models": models,
                "disabled_models": [d for d in disabled if d],
            })
        data = self._load()
        model = data.get("model") if isinstance(data.get("model"), dict) else {}
        model["providers"] = out
        if active:
            model["active"] = str(active)
        data["model"] = model
        self._save(data)
        return self.view()

    def save_map(self, providers: list[dict[str, Any]],
                 active: str = "") -> dict[str, Any]:
        if not isinstance(providers, list):
            raise ProviderError("providers 必须是数组")
        known = {c["id"]: c for c in MAP_CATALOG}
        out: list[dict[str, Any]] = []
        for idx, item in enumerate(providers):
            if not isinstance(item, dict):
                continue
            pid = str(item.get("id") or "").strip()
            if not pid:
                continue
            cat = known.get(pid)
            out.append({
                "id": pid,
                "enabled": bool(item.get("enabled", True)),
                "order": int(item.get("order", idx) or 0),
            })
        data = self._load()
        mp = data.get("map") if isinstance(data.get("map"), dict) else {}
        mp["providers"] = out
        if active:
            mp["active"] = str(active)
        data["map"] = mp
        self._save(data)
        return self.view()

    def activate(self, kind: str, provider_id: str) -> dict[str, Any]:
        data = self._load()
        section = data.get(kind) if isinstance(data.get(kind), dict) else {}
        section["active"] = str(provider_id)
        data[kind] = section
        self._save(data)
        return self.view()

    # ---------------- 连通性 ----------------

    def fetch_models(self, provider_id: str) -> dict[str, Any]:
        """问供应商要模型清单。

        OpenAI 兼容协议都有 `GET {base}/models`。
        有的厂商（DeepSeek、智谱）不开这个接口——那就返回明确的
        「这家不给列模型」而不是把错误甩给用户。
        """
        view = self.view()["model"]
        item = next((p for p in view["providers"] if p["id"] == provider_id), None)
        if item is None:
            raise ProviderError(f"没有这个供应商：{provider_id}")
        base = item["base_url"].strip().rstrip("/")
        if not base:
            raise ProviderError("先填服务地址")
        key = self._key("model", provider_id)
        url = f"{base}/models"
        headers = {"Accept": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        try:
            data = get_json(url, timeout=15.0, headers=headers)
        except HttpError as e:
            if e.status in (401, 403):
                raise ProviderError("Key 不对（服务端说没权限）") from e
            if e.status == 404:
                raise ProviderError(
                    "这家不提供「列模型」接口 —— 模型名手填就行") from e
            raise ProviderError(f"HTTP {e.status}") from e
        except TransportError as e:
            raise ProviderError(f"连不上：{e}") from e
        except Exception as e:
            raise ProviderError(str(e)) from e
        raw = data.get("data")
        ids: list[str] = []
        if isinstance(raw, list):
            for r in raw:
                if isinstance(r, dict) and r.get("id"):
                    ids.append(str(r["id"]))
                elif isinstance(r, str):
                    ids.append(r)
        return {"models": ids, "count": len(ids)}

    def test_model(self, provider_id: str) -> dict[str, Any]:
        """试一下这家能不能用。

        判据不是「列模型成功」——有些厂商不开那个接口。
        判据是**真的发一次最小的对话请求**，
        这样能同时验掉「Key 对但模型名写错」的情况。
        """
        view = self.view()["model"]
        item = next((p for p in view["providers"] if p["id"] == provider_id), None)
        if item is None:
            raise ProviderError(f"没有这个供应商：{provider_id}")
        base = item["base_url"].strip().rstrip("/")
        if not base:
            raise ProviderError("先填服务地址")
        key = self._key("model", provider_id)
        if not key:
            raise ProviderError("还没填 API Key")
        enabled_models = [m["id"] for m in item["models"] if m.get("enabled")]
        model = enabled_models[0] if enabled_models else ""
        if not model:
            raise ProviderError("这个供应商还没选模型")
        headers = {"Content-Type": "application/json",
                   "Authorization": f"Bearer {key}"}
        payload = {"model": model, "max_tokens": 1,
                   "messages": [{"role": "user", "content": "hi"}]}
        from ..infra.http import post_json
        try:
            post_json(f"{base}/chat/completions", payload, timeout=20.0,
                      headers=headers)
        except HttpError as e:
            body = (e.body or "")[:200]
            if e.status in (401, 403):
                raise ProviderError("Key 不对（服务端说没权限）") from e
            if e.status == 404:
                raise ProviderError(f"模型名不对：{model}") from e
            raise ProviderError(f"HTTP {e.status} {body}") from e
        except TransportError as e:
            raise ProviderError(f"连不上：{e}") from e
        except Exception as e:
            raise ProviderError(str(e)) from e
        return {"ok": True, "model": model, "message": "连上了"}

    def map_keys(self) -> dict:
        """给**本机 App** 用的地图 key。

        ## 为什么这把接口单独开一个

        别的接口一律不回显 Key（只说「有没有」）。但地图的 key
        **必须**回到网页层：
          - JS API 的 key 要拼在加载脚本的 URL 上；
          - Web 服务的 key 要拼在请求的 query 上。

        所以它本来就要出现在网络请求里，回显给本机 App
        **不构成新的泄露**——真正的边界是高德那套：
        key 绑包名 + 签名 SHA1（或者 IP 白名单），别人拿到也用不了。

        这个接口只被本机 App 调用（127.0.0.1 + 每次启动重新生成的令牌）。

        ## 返回什么

            js            Web 端(JS API) 的 key
            js_security   JS 安全密钥
            web           Web 服务（算路/地理编码）的 key
        """
        out: dict[str, dict[str, str]] = {}
        for cat in MAP_CATALOG:
            pid = cat["id"]
            slots: dict[str, str] = {}
            for slot in cat.get("slots", []):
                name = str(slot.get("slot", ""))
                slots[name] = self._key("map", pid, name)
            if any(slots.values()):
                out[pid] = slots
        return out

    def test_map(self, provider_id: str, slot: str = "web") -> dict[str, Any]:
        """用地图 web 服务验一下 key。

        拿一个固定坐标做逆地理编码——这个接口**任何 key 都能调**，
        区别只在于 key 对不对、额度够不够。
        """
        key = self._key("map", provider_id, slot)
        if not key:
            raise ProviderError("还没填 Key")
        probe = MAP_WEB_PROBE.get(provider_id)
        if probe is None:
            raise ProviderError("这家没有可用的 Web 服务探测接口")
        url = probe["base"] + probe["query"].replace("{key}", key)
        try:
            data = get_json(url, timeout=15.0)
        except HttpError as e:
            if e.status in (401, 403):
                raise ProviderError("Key 不对（服务端说没权限）") from e
            raise ProviderError(f"HTTP {e.status}") from e
        except TransportError as e:
            raise ProviderError(f"连不上：{e}") from e
        except Exception as e:
            raise ProviderError(str(e)) from e
        status = str(data.get("status", ""))
        if status and status not in ("0", "1"):
            info = str(data.get("info") or data.get("message") or "")
            raise ProviderError(f"Key 被拒了：{info or '服务商没给理由'}")
        if provider_id == "amap" and str(data.get("status")) != "1":
            raise ProviderError("Key 被拒了：高德说这个 key 不合法")
        if provider_id == "baidu" and int(data.get("status", 0) or 0) != 0:
            raise ProviderError("Key 被拒了：百度说这个 AK 不合法")
        if provider_id == "tencent" and int(data.get("status", 0) or 0) != 0:
            raise ProviderError("Key 被拒了：腾讯说这个 key 不合法")
        return {"ok": True, "message": "连上了"}
