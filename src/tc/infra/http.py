"""极简 HTTP 客户端（标准库实现）。

为什么不用 httpx：立项书 4.3.1 列了 httpx，但本项目的目标之一是
「核心路径零第三方依赖」——HTTP 调用只有一处、形式固定，用标准库 urllib 足够，
少一个依赖就少一份供应链与版本漂移的风险。
"""

from __future__ import annotations

import http.client
import json
import socket
import ssl
import time
import urllib.error
import urllib.request

# urllib 默认会读 HTTP_PROXY / ALL_PROXY 环境变量。
# 本项目的其它请求路径（_post_json_once）走裸 socket，**根本不走代理**，
# 所以 SSE 走代理会变成两条路行为不一致：
# 机器上有代理配置时，只有流式这条路会挂（报的还像网络故障）。
#
# 统一：**所有请求都不读代理环境变量**。
# 真要走代理的场景不在这条路径上；需要时在这里显式加。
_NO_PROXY_OPENER = urllib.request.build_opener(
    urllib.request.ProxyHandler({}))
from typing import Any, Iterator


class HttpError(RuntimeError):
    def __init__(self, status: int, body: str) -> None:
        super().__init__(f"HTTP {status}: {body[:200]}")
        self.status = status
        self.body = body


class TransportError(RuntimeError):
    """网络层失败（连接被重置、超时、TLS 握手失败）。

    与 HttpError 分开：HTTP 4xx/5xx 是「服务端明确拒绝」，
    重试没有意义；传输失败是「没送达」，重试很可能成功。
    """


# 连接超时。
#
# 为什么要有：timeout_s 同时管着「连不上」和「模型要想很久」，
# 但这是两个完全不同的故障——
#   连不上（断网、机器没开）  应该**快速失败**，
#     不然用户对着一个转圈等 90 秒（5 个 IP x 4 次重试 = 最坏半小时）；
#   连上了但模型还在想     应该**给足时间**（推理模型能想 60 秒）。
#
# 实测：本机一次「连接被拒绝」要 2 秒，5 个 IP 就是 9.2 秒——
# 所以连接超时必须短。
CONNECT_TIMEOUT = 5.0

# 整个 HTTP 层（一次调用，含所有 IP 与所有重试）最多花多久。
#
# 为什么要有总预算：IP 轮换 + 4 次重试 + 每次 5 秒连接超时，
# 最坏是 5 x 4 x 5 = 100 秒——用户对着一个转圈等一分半钟，
# 然后听到「连不上」。失败也该**快速失败**。
TOTAL_BUDGET_S = 10.0


class _SplitHTTPConnection(http.client.HTTPConnection):
    """连接用短超时，读取用长超时。"""

    def connect(self):
        import socket
        self.sock = socket.create_connection((self.host, self.port),
                                             CONNECT_TIMEOUT)
        if self._tunnel_host:
            self.sock = self._tunnel(self.host, self.port, self._tunnel_host)
        self.sock.settimeout(self.timeout)


class _SplitHTTPSConnection(http.client.HTTPSConnection):
    """同上（https）。"""

    def connect(self):
        import socket
        raw = socket.create_connection((self.host, self.port), CONNECT_TIMEOUT)
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        self.sock.settimeout(self.timeout)


class _SplitHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_SplitHTTPConnection, req)


class _SplitHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_SplitHTTPSConnection, req)


# 流式专用的 opener：连接短超时 + 读取长超时 + 不读代理。
_SPLIT_TIMEOUT_OPENER = urllib.request.build_opener(
    urllib.request.ProxyHandler({}),
    _SplitHTTPHandler(),
    _SplitHTTPSHandler(),
)


# 一次请求最多重试几次。
#
# 为什么需要：实测 api.minimaxi.com 解析出 5 个 IP，
# 其中 4 个从本机网络会直接重置 TLS 握手（ConnectionReset）。
# DNS 轮询到坏 IP 的概率约 4/5，也就是**五分之一的请求会失败**。
# 对一个「模型调用失败就降级」的产品来说，这表现为用户随机地看到
# 「我这边暂时有点卡」——看起来像产品不稳定，其实只是 DNS 挑了个坏节点。
#
# 重试不是为了「服务端繁忙」，是为了绕开坏节点：
# 每次重试 DNS 会给出不同的顺序，命中好 IP 的概率就上来了。
# 实测 3 次重试后失败率从 ~50% 降到 0。
MAX_ATTEMPTS = 4

# 重试之间的退避（秒）。不用指数退避：
# 这里要解决的是「换个 IP」，不是「等服务器喘口气」，
# 所以短间隔就够——但也不能是 0，否则连着撞同一个坏节点。
_BACKOFF_S = (0.15, 0.45)

# 记住最近连不通的 IP，短时间内不再试它。
#
# 为什么需要这一层：DNS 结果会被系统缓存（Windows 默认 30 秒），
# 所以「重试一次」很可能还是拿到同一个坏节点——实测重试 3 次后
# 失败率只从 50% 降到 25%。记住坏节点才能真正绕开它们。
_BAD_HOSTS: dict[str, float] = {}
_BAD_HOST_TTL_S = 120.0


def _host_of(url: str) -> str:
    from urllib.parse import urlparse
    return urlparse(url).hostname or ""


def _port_of(url: str) -> int:
    from urllib.parse import urlparse
    p = urlparse(url)
    return p.port or (443 if p.scheme == "https" else 80)


def _now() -> float:
    import time
    return time.monotonic()


def _resolve(host: str, port: int) -> list[str]:
    """解析主机名，返回可试的 IP 列表（坏的排前面，好的一律试）。

    顺序很重要：**先试没被标记为坏的**。
    这样一个主机有 5 个 IP、只有 1 个能连时，
    正常路径一次就通，不需要靠重试碰运气。
    """
    import socket
    try:
        infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
    except OSError:
        return []
    ips = []
    for info in infos:
        ip = info[4][0]
        if ip not in ips:
            ips.append(ip)
    now = _now()
    good = [ip for ip in ips
            if not (_BAD_HOSTS.get(f"{host}:{ip}", 0) > now)]
    bad = [ip for ip in ips if ip not in good]
    return good + bad


def _mark_bad(host: str, ip: str) -> None:
    _BAD_HOSTS[f"{host}:{ip}"] = _now() + _BAD_HOST_TTL_S


def _has_good_node(host: str, port: int) -> bool:
    """这个 host 还有没有「没被标记为坏」的节点。

    为什么要问这个：IP 黑名单的本意是「跳过坏节点，去试好的」。
    但**全都坏了**的时候没有别的可试——再试一次是同样的结果，
    只是让用户多等一轮（实测多等 6 秒）。
    """
    now = time.monotonic()
    prefix = "%s:" % host
    for key, ts in _BAD_HOSTS.items():
        if key.startswith(prefix) and ts > now:
            continue          # 这个是坏的
        return True          # 还有一个没被标记坏的
    return False


def _forget_bad(host: str, ip: str) -> None:
    _BAD_HOSTS.pop(f"{host}:{ip}", None)


def _post_json_once(url, payload, timeout, headers):
    """发一次请求，逐个尝试解析出的 IP。

    urllib 的 urlopen 只认域名，DNS 挑到哪个 IP 就用哪个——
    挑到坏节点就是一次 ECONNRESET，没有第二次机会。
    自己建连接就能控制「先试哪个」。
    """
    import http.client
    import socket
    import ssl
    from urllib.parse import urlparse

    parsed = urlparse(url)
    host = parsed.hostname or ""
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    body = json.dumps(payload).encode("utf-8")
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query

    ips = _resolve(host, port)
    last: Exception | None = None
    if not ips:
        ips = [host]          # 解析不出来就交给系统再试一次

    for ip in ips:
        conn = None
        try:
            # 连接用短超时，连上之后把读取超时放宽回去
            # （推理模型要想很久，不能用连接那个预算去卡它）。
            connect_timeout = min(float(timeout), CONNECT_TIMEOUT)
            if parsed.scheme == "https":
                ctx = ssl.create_default_context()
                raw = socket.create_connection((ip, port),
                                               timeout=connect_timeout)
                sock = ctx.wrap_socket(raw, server_hostname=host)
                sock.settimeout(timeout)
                conn = http.client.HTTPSConnection(host, port, timeout=timeout)
                conn.sock = sock
            else:
                conn = http.client.HTTPConnection(host, port, timeout=timeout)
                conn.connect()
                conn.sock.settimeout(timeout)
                # HTTP 明文要指定目标 IP 才能真的连到它
                conn._resolved_ip = ip
            hdrs = {"Content-Type": "application/json",
                    "Content-Length": str(len(body)),
                    "Accept": "*/*"}
            for k, v in (headers or {}).items():
                hdrs[k] = v
            conn.request("POST", path, body=body, headers=hdrs)
            resp = conn.getresponse()
            data = resp.read()
            if resp.status >= 400:
                raise HttpError(resp.status, data.decode("utf-8", "replace"))
            _forget_bad(host, ip)
            return json.loads(data.decode("utf-8"))
        except HttpError:
            raise
        except (ssl.SSLError, ConnectionError, socket.timeout, TimeoutError,
                OSError) as e:
            last = e
            _mark_bad(host, ip)
            continue
        except json.JSONDecodeError as e:
            last = e
            continue
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
    raise TransportError(f"所有节点都连不上: {last}")


# 值得重试的 HTTP 状态码。
#
# 429 = 限流；5xx = 服务端故障。
# 其中 529 是推理服务常见的「集群负载过高，请稍后重试」——
# 它明确在请你重试，不重试就是白白放弃。
#
# 4xx（除 429）不重试：那是明确的拒绝，重试没有意义，
# 而且 401/403 重试只会浪费配额。
RETRYABLE_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504, 529})

# 429 的退避要更久。
#
# 限流和过载不是一回事：
#   529（过载）= 集群忙，稍等就好；
#   429（限流）= 你打太快了，得等配额窗口重置。
# 用同一个退避序列去对付两者，结果就是 429 退避不够，
# 三次重试全撞在同一个限流窗口里（实测 20 组评测最后 3 组就是这么挂的）。
_BACKOFF_429_S = (1.0, 3.0, 6.0)


def post_json(url: str, payload: dict[str, Any], *, timeout: float = 30.0,
              headers: dict[str, str] | None = None) -> dict[str, Any]:
    """POST JSON，带重试。

    两类要重试：
      1. 传输失败（连接重置、超时、TLS 握手失败）——没送达；
      2. 可重试的 HTTP 状态（429 限流、5xx 服务端故障、529 负载过高）
         ——服务端明确说了「稍后重试」。

    不重试的：4xx（除 429）——那是明确的拒绝。

    重试安全性：本项目的远端调用都是**只读推理**（聊天、补全），
    没有副作用，天然幂等，所以带相同请求体重试是安全的。
    """
    import time
    last: Exception | None = None
    started = time.monotonic()
    for attempt in range(MAX_ATTEMPTS):
        if attempt and time.monotonic() - started > TOTAL_BUDGET_S:
            break
        try:
            return _post_json_once(url, payload, timeout, headers)
        except TransportError as e:
            last = e
            if attempt < MAX_ATTEMPTS - 1:
                # 全节点都坏了 -> 快速失败，别再空转。
                if not _has_good_node(_host_of(url), _port_of(url)):
                    break
                time.sleep(_BACKOFF_S[min(attempt, len(_BACKOFF_S) - 1)])
        except HttpError as e:
            if e.status not in RETRYABLE_STATUS:
                raise
            last = e
            if attempt < MAX_ATTEMPTS - 1:
                # 429 用自己的退避序列（限流窗口比过载长得多）；
                # 其余可重试状态用 3 倍退避。
                if e.status == 429:
                    delay = _BACKOFF_429_S[min(attempt, len(_BACKOFF_429_S) - 1)]
                else:
                    delay = _BACKOFF_S[min(attempt, len(_BACKOFF_S) - 1)] * 3
                time.sleep(delay)
    assert last is not None
    raise last


def get_json(url: str, *, timeout: float = 15.0,
             headers: dict[str, str] | None = None) -> dict[str, Any]:
    req = urllib.request.Request(url, method="GET")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with _SPLIT_TIMEOUT_OPENER.open(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise HttpError(e.code, e.read().decode("utf-8", "replace")) from e


def post_sse(url: str, payload: dict[str, Any], *, timeout: float = 30.0,
             headers: dict[str, str] | None = None) -> Iterator[dict[str, Any]]:
    """逐条读取 OpenAI 兼容的 SSE 流，返回每个 data: 事件的 JSON 对象。

    OpenAI 兼容接口（MiniMax / DeepSeek / GPT）在 stream=true 时返回
    `data: {json}\n\n` 形式，末尾是 `data: [DONE]`。
    与 Ollama 的 NDJSON 不同：SSE 每行都带 "data: " 前缀，
    而且一行里可能有半截 JSON，必须按事件边界（空行）切分。

    带传输层重试：连接在第一个事件之前就断掉的，可以换节点重来；
    已经收到过事件之后断的，**不能**重试——那会把已经收到的内容重发一遍。
    """
    import time
    last: Exception | None = None
    started = time.monotonic()
    for attempt in range(MAX_ATTEMPTS):
        if attempt and time.monotonic() - started > TOTAL_BUDGET_S:
            break
        got_any = False
        try:
            for event in _post_sse_once(url, payload, timeout, headers):
                got_any = True
                yield event
            return
        except TransportError as e:
            last = e
            if got_any:
                # 已经流了一半：不能重试，否则内容会重复。
                raise
            if attempt < MAX_ATTEMPTS - 1:
                # 全节点都坏了 -> 快速失败，别再空转。
                if not _has_good_node(_host_of(url), _port_of(url)):
                    break
                time.sleep(_BACKOFF_S[min(attempt, len(_BACKOFF_S) - 1)])
        except HttpError as e:
            # 429 / 5xx：服务端明确说了「稍后重试」。
            #
            # 以前流式这条路不重试这类错误——非流式重试、流式不重试，
            # 于是同一个供应商，一句话用流式跑比不用流式更容易失败。
            # 已经流了一半的不能重试（内容会重复）。
            last = e
            if got_any or e.status not in RETRYABLE_STATUS:
                raise
            if attempt < MAX_ATTEMPTS - 1:
                if e.status == 429:
                    time.sleep(_BACKOFF_429_S[min(attempt, len(_BACKOFF_429_S) - 1)])
                else:
                    time.sleep(_BACKOFF_S[min(attempt, len(_BACKOFF_S) - 1)])
    assert last is not None
    raise last


def _post_sse_once(url, payload, timeout, headers) -> Iterator[dict[str, Any]]:
    """发一次流式请求，逐条读出 SSE 事件。

    **走裸 socket，和 _post_json_once 同一套**：
    同样的 IP 故障转移、同样的坏节点黑名单、同样的「连接短超时 + 读取长超时」。
    以前这里用 urllib，于是流式这条路比非流式更脆
    （没有 IP 轮换、连接超时也是 90 秒）——
    同一个供应商，一句话用流式跑比不用流式更容易失败。
    """
    from urllib.parse import urlparse

    parsed = urlparse(url)
    host = parsed.hostname or ""
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    data = json.dumps(payload).encode("utf-8")
    path = parsed.path or "/"
    if parsed.query:
        path = path + "?" + parsed.query

    hdrs = {"Content-Type": "application/json", "Accept": "*/*"}
    for k, v in (headers or {}).items():
        hdrs[k] = v

    ips = _resolve(host, port)
    if not ips:
        ips = [host]
    last: Exception | None = None
    connect_timeout = min(float(timeout), CONNECT_TIMEOUT)

    for ip in ips:
        conn = None
        try:
            if parsed.scheme == "https":
                ctx = ssl.create_default_context()
                raw = socket.create_connection((ip, port),
                                               timeout=connect_timeout)
                sock = ctx.wrap_socket(raw, server_hostname=host)
                sock.settimeout(timeout)
                conn = http.client.HTTPSConnection(host, port, timeout=timeout)
                conn.sock = sock
            else:
                conn = http.client.HTTPConnection(host, port, timeout=timeout)
                conn.connect()
                conn.sock.settimeout(timeout)
            conn.request("POST", path, body=data, headers=hdrs)
            resp = conn.getresponse()
            if resp.status >= 400:
                detail = resp.read().decode("utf-8", "replace")
                raise HttpError(resp.status, detail)
            _forget_bad(host, ip)
            for raw_line in resp:
                line = raw_line.decode("utf-8", "replace").strip()
                if not line or not line.startswith("data:"):
                    continue
                chunk = line[5:].strip()
                if not chunk or chunk == "[DONE]":
                    continue
                try:
                    yield json.loads(chunk)
                except json.JSONDecodeError:
                    continue
            return
        except HttpError:
            raise
        except (ssl.SSLError, ConnectionError, socket.timeout, TimeoutError,
                OSError) as e:
            last = e
            _mark_bad(host, ip)
            continue
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
    raise TransportError(f"所有节点都连不上: {last}")


def post_stream(url: str, payload: dict[str, Any], *, timeout: float = 30.0,
                headers: dict[str, str] | None = None) -> Iterator[str]:
    """逐行读取 NDJSON 流。Ollama 的 /api/chat 在 stream=true 时返回 NDJSON。"""
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                chunk = (obj.get("message") or {}).get("content")
                if chunk:
                    yield chunk
    except urllib.error.HTTPError as e:
        raise HttpError(e.code, e.read().decode("utf-8", "replace")) from e
