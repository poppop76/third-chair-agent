# -*- coding: utf-8 -*-
"""地图供应商的选择与可用性。

## 它存在哪一层，为什么

    **设备域**（这一层），不是账号域。

    因为地图 key 是**按安装**绑的——三家平台都要
    「包名 + 签名 SHA1」才能用得上，而调试版和发布版的 SHA1 不一样。
    换设备、换构建变体，key 就不成立了。
    所以「用哪家地图」是**这台设备**的事，不是「这个人」的事。

    账号域那边不存 key、不存选择。

## 里面**不存**什么

    **不存 key。**
    key 编译期就打进 APK 了（local.properties -> manifestPlaceholders），
    运行时这一层只知道「哪几家能用」，
    不知道它们的 key 是什么、也不需要知道。
    这样即使这个文件被翻出来，也拿不到任何能直接调用地图的凭据。

## 可用性是谁测的

    **宿主（Android）**。
    只有真正初始化过 SDK 才知道 key 配没配对、包名对不对、
    配额有没有用完——这些都在宿主那边。
    宿主探测完，把「哪几家能用」报上来，这里只存结论。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..infra.atomicio import atomic_write_json

#: 支持的地图供应商。
PROVIDERS = ("amap", "baidu", "tencent")

PROVIDER_INFO: dict[str, dict[str, str]] = {
    "amap": {
        "name": "高德地图",
        # 高德原生就是 GCJ-02，不用转。
        "native_cs": "gcj02",
        "key_hint": "AMAP_KEY（高德开放平台，包名 + SHA1 绑定）",
    },
    "baidu": {
        "name": "百度地图",
        # 百度原生是 BD-09，要转成 GCJ-02 才能跟别人对齐。
        "native_cs": "bd09",
        "key_hint": "BAIDU_AK（百度开放平台，应用标识 + SHA1 绑定）",
    },
    "tencent": {
        "name": "腾讯地图",
        "native_cs": "gcj02",
        "key_hint": "TENCENT_KEY（腾讯位置服务，服务名 + SHA1 绑定）",
    },
}

#: 存储文件名（放在 state 目录下面）。
FILE_NAME = "map_provider.json"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class MapProviderStore:
    """地图供应商配置的读写。

    内存版（root=None）给测试和「没有文件后端」的场合用。
    """

    def __init__(self, root: Path | str | None = None) -> None:
        self.root = Path(root) if root is not None else None
        self._mem: dict[str, Any] = {}

    def _path(self) -> Path | None:
        if self.root is None:
            return None
        return self.root / FILE_NAME

    # ---- 读 ----

    def get(self) -> dict:
        """当前配置（永远是完整的一组字段，缺的就补默认）。"""
        raw = self._read()
        selected = str(raw.get("selected", "") or "")
        if selected not in PROVIDERS:
            selected = ""
        available = [str(x) for x in (raw.get("available") or [])
                     if str(x) in PROVIDERS]
        route_provider = str(raw.get("route_provider", "") or "")
        if route_provider not in PROVIDERS:
            route_provider = selected
        return {
            "selected": selected,
            "available": available,
            "route_provider": route_provider,
            "native_coordinate_system": (
                PROVIDER_INFO[selected]["native_cs"] if selected else "gcj02"),
            "updated_at": str(raw.get("updated_at", "") or ""),
        }

    def _read(self) -> dict:
        p = self._path()
        if p is None:
            return dict(self._mem)
        if not p.exists():
            return {}
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return {}
        return data if isinstance(data, dict) else {}

    # ---- 写 ----

    def set(self, *, selected: str | None = None,
            available: list[str] | None = None,
            route_provider: str | None = None) -> dict:
        """更新配置。

        只改传进来的字段——没传的保持原样
        （宿主只想报一次「可用列表」，不该顺手把用户的选择抹掉）。
        """
        cur = self.get()
        if selected is not None:
            sel = str(selected or "").strip().lower()
            if sel and sel not in PROVIDERS:
                raise KeyError(f"不认识的地图供应商：{selected!r}"
                               f"（可用：{'、'.join(PROVIDERS)}）")
            cur["selected"] = sel
            # 选了哪家，路径规划默认就用哪家。
            if route_provider is None:
                cur["route_provider"] = sel
        if available is not None:
            seen: list[str] = []
            for item in available:
                key = str(item or "").strip().lower()
                if key in PROVIDERS and key not in seen:
                    seen.append(key)
            cur["available"] = seen
        if route_provider is not None:
            rp = str(route_provider or "").strip().lower()
            if rp and rp not in PROVIDERS:
                raise KeyError(f"不认识的地图供应商：{route_provider!r}")
            cur["route_provider"] = rp
        cur["updated_at"] = _now_iso()
        cur["native_coordinate_system"] = (
            PROVIDER_INFO[cur["selected"]]["native_cs"]
            if cur["selected"] else "gcj02")
        self._write(cur)
        return cur

    def _write(self, data: dict) -> None:
        p = self._path()
        if p is None:
            self._mem = dict(data)
            return
        p.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(p, data)

    def clear(self) -> None:
        p = self._path()
        if p is None:
            self._mem = {}
            return
        if p.exists():
            p.unlink()

    # ---- 给界面看的 ----

    @staticmethod
    def catalog() -> list[dict]:
        """三家地图的说明（界面据此显示「去哪儿申请 key」）。"""
        return [
            {
                "id": key,
                "name": PROVIDER_INFO[key]["name"],
                "native_coordinate_system": PROVIDER_INFO[key]["native_cs"],
                "key_hint": PROVIDER_INFO[key]["key_hint"],
            }
            for key in PROVIDERS
        ]
