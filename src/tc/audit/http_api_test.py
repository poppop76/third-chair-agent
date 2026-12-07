# -*- coding: utf-8 -*-
"""HTTP 门面的自检。

三件事，每一件对应一种「漂了但没人发现」：

    1. 路由表里的引擎方法都存在
       —— 不存在的话，调用时返回 400「未知方法」，
       而且只有跑到那个端点才会发现。

    2. 路由表不造契约里没有的端点
       —— 契约是真相源（docs/contract/tc-api-v1.schema.json）。
       多出来的端点会让宿主以为它能用。

    3. 契约里的端点不漏
       —— 漏了的话，手机上某个页面就点不动。
       唯一豁免的是 /v1/chat/stream：流式要走 SSE/NDJSON，
       不是「一次请求一次响应」，这一版没做。

另外顺手验一下：路径模板能编译、参数构造器不炸。

跑法：
    python -m unittest src.tc.audit.http_api_test
"""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

from ..plugin.http_api import _COMPILED, _ROUTES
from ..plugin.worker import _METHOD_TABLE

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SCHEMA = _REPO_ROOT / "docs" / "contract" / "tc-api-v1.schema.json"

# 契约里有、但这一版没实现的端点。
#
# 流式要一路往连接里推事件，是 SSE/NDJSON 的活儿，
# 和「一次请求一次响应」不是一回事。没做就明说，别假装有。
_EXEMPT: set[str] = {"POST /v1/chat/stream"}


def _schema_endpoints() -> set[str]:
    if not _SCHEMA.exists():
        return set()
    data = json.loads(_SCHEMA.read_text(encoding="utf-8"))
    out: set[str] = set()
    for path, ops in (data.get("paths") or {}).items():
        for method in ops:
            if method.lower() in ("get", "post", "put", "delete", "patch"):
                out.add(f"{method.upper()} {path}")
    return out


class HttpApiRoutesTest(unittest.TestCase):

    def test_engine_methods_exist(self) -> None:
        """路由表里的引擎方法都得在 worker 的方法表里。"""
        missing = []
        for _method, _path, engine, _builder in _ROUTES:
            if engine not in _METHOD_TABLE:
                missing.append(engine)
        self.assertEqual(
            [], sorted(set(missing)),
            "路由表引用了 worker 没有的引擎方法——调用时会返回「未知方法」",
        )

    def test_paths_compile(self) -> None:
        """路径模板要能编译成正则。"""
        for _m, template, regex, _engine, _builder in _COMPILED:
            self.assertIsNotNone(regex.match(template.replace("{trace_id}", "x")),
                                 f"{template} 匹配不了自己")

    def test_param_builders_do_not_raise(self) -> None:
        """参数构造器在空输入下也不能炸。"""
        for _m, _path, _engine, builder in _ROUTES:
            params = builder({}, {}, {})
            self.assertIsInstance(params, dict, f"{_path} 的参数构造器没返回字典")

    def test_no_endpoint_outside_contract(self) -> None:
        """不造契约里没有的端点。"""
        schema = _schema_endpoints()
        if not schema:
            self.skipTest(f"契约文件不在：{_SCHEMA}")
        extra = [
            f"{method} {template}"
            for (method, template, _e, _b) in _ROUTES
            if f"{method} {template}" not in schema
        ]
        self.assertEqual([], sorted(extra), "这些端点不在契约里")

    def test_contract_endpoints_are_covered(self) -> None:
        """契约里的端点别漏（除了显式豁免的）。"""
        schema = _schema_endpoints()
        if not schema:
            self.skipTest(f"契约文件不在：{_SCHEMA}")
        mine = {f"{method} {template}" for (method, template, _e, _b) in _ROUTES}
        missing = sorted(schema - mine - _EXEMPT)
        self.assertEqual([], missing, "契约里有、这一版没实现的端点")

    def test_exempt_endpoints_still_exist_in_contract(self) -> None:
        """豁免的端点必须真的在契约里（免得豁免的东西早没了）。"""
        schema = _schema_endpoints()
        if not schema:
            self.skipTest(f"契约文件不在：{_SCHEMA}")
        for key in _EXEMPT:
            self.assertIn(key, schema, f"豁免的 {key} 不在契约里了，可以去掉豁免")


if __name__ == "__main__":
    unittest.main()
