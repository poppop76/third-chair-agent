# -*- coding: utf-8 -*-
"""终端交互。

命令表见立项书 4.11。没有界面意味着所有行为都必须可被脚本断言，
所以每个命令都有确定的退出码与确定的副作用。

**这一层是插件的第一个用户。**

终端不直接摸引擎——它只调用 `tc.plugin` 公开的那几个能力入口
（chat / confirm / memory / mediation / describe）。
这样做的收益不是「架构好看」，而是：
    - 终端验证的就是插件用户拿到的东西，
      终端跑通了，插件才算跑通；
    - 能力只有一份实现。终端与插件各写一遍，
      迟早会在某一边修好、另一边还坏着。
"""

from __future__ import annotations

import json
import queue
import sys
import threading
from pathlib import Path
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .app import App
from .config import load_config
from .plugin import (
    LEVEL_HINTS, LEVEL_LABELS, LEVEL_PRIVATE, LEVEL_SHARED,
    MediationProtocolError,
)
from .ui import PixelUI
from .ui.typing import Typewriter

PROMPT = "> "


def _level_of(raw: str) -> str:
    """把用户写的级别名翻成枚举值。

    认中文名（隐私 / 公开）与英文名（private / shared）。
    认不出来就按**隐私**处理——
    级别这一格猜错的代价是把私事摊开给另一半，
    所以宁可往严的一边倒。
    """
    s = str(raw or "").strip()
    if s in (LEVEL_SHARED, LEVEL_LABELS[LEVEL_SHARED], "双方", "公开"):
        return LEVEL_SHARED
    return LEVEL_PRIVATE


class _InputReader:
    """后台读输入的线程。

    为什么要有：一轮对话要好几秒，这几秒里**没有人去读终端**——
    用户敲的字会被终端回显出来，但一直没人取。
    等这一轮跑完才读到，用户会觉得「我说了话它没听见」。

    所以把读输入放到后台线程，主线程从队列里取。
    读到一行时的回调（on_line）用来做一件事：
    **如果这一轮还在跑，就把当前轮中止掉**——
    用户等不及又说了话，那多半是想换个说法，
    让它先说完再回答是浪费他时间。

    Ctrl-C 归主线程处理（取消当前轮 / 退出），
    这个线程里遇到 KeyboardInterrupt 就继续读。
    """

    def __init__(self) -> None:
        self.q: "queue.Queue[str]" = queue.Queue()
        self.on_line = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, daemon=True,
                                       name="tc-input")
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                line = input()
            except EOFError:
                # 输入流结束了（管道读完 / Ctrl-D）。
                # 塞一个 None 当哨兵——主线程在队列上等着，
                # 没有哨兵它会一直等到天荒地老。
                self.q.put(None)
                break
            except KeyboardInterrupt:
                # Ctrl-C 是发给整个进程组的，主线程也会收到。
                # 这里不退出，继续读——否则一次 Ctrl-C 之后终端就哑了。
                continue
            if self.on_line is not None:
                try:
                    self.on_line(line)
                except Exception:
                    pass
            self.q.put(line)

    def get(self, timeout: float | None = None) -> str | None:
        """取一行。返回 None 表示「输入流结束了」。

        注意：超时也返回 None，但超时只在**显式传了 timeout** 时才发生。
        """
        try:
            return self.q.get(timeout=timeout)
        except queue.Empty:
            return None

    def stop(self) -> None:
        self._stop.set()


# ---------- 形态说明 ----------
MODE_DESC = {
    "chat": "日常陪伴（说的话只有你知道）",
    "private": "私密倾诉（写进只有你可见的那一层）",
    "mediation": "冲突翻译（双方都在场才进行）",
}


def _role_lines(chair, mode: str) -> list[str]:
    """这个 AI 的角色设定：它是谁、什么人格、和你的关系、不做什么。

    这是**给人看的设定**，不是产品行为——所以放在 CLI 这一侧，不进引擎。
    """
    p = getattr(chair, "persona", None)
    pname = getattr(p, "name", None) or "默认"
    pdesc = getattr(p, "desc", "") or ""
    return [
        "  它是谁       %s —— 关系辅助型 AI 伴侣" % getattr(chair, "name", "第三把椅子"),
        "  人格         %s%s" % (pname, ("（%s）" % pdesc) if pdesc else ""),
        "  和你的关系   陪你聊、帮你记；你需要的时候，"
        "替你把想说的话递到对方那边",
        "  它不做       不替你表态 · 不把你的私话传给对方 · "
        "不劝分劝合 · 不做心理诊断",
        "  现在的形态   %s" % MODE_DESC.get(mode, mode),
    ]


def _local_time(ts: str) -> str:
    """时间戳转本地时间显示。

    存的是 UTC（跨时区不出错），但给人看要本地时间——
    不然「09:09」和墙上的「17:09」对不上，很别扭。
    """
    if not ts:
        return ""
    try:
        dt = datetime.fromisoformat(ts)
    except ValueError:
        return ts[:19].replace("T", " ")
    if dt.tzinfo is not None:
        dt = dt.astimezone()
    return dt.strftime("%Y-%m-%d %H:%M:%S")

def _one_line(text: str, limit: int = 46) -> str:
    """压成一行、限长——历史记录要一眼扫得完。"""
    s = " ".join((text or "").split())
    if len(s) > limit:
        s = s[:limit] + "…"
    return s


@dataclass
class Command:
    name: str
    args: str
    desc: str


COMMANDS = [
    Command("/help", "", "显示命令表"),
    Command("(直接说话)", "", "不用命令，直接说就行"),
    Command("/status", "", "显示当前形态、状态量、模型与索引状态"),
    Command("/ai", "", "看这个 AI 的设定：它是谁、什么人格、和你的关系、不做什么"),
    Command("/mode", "<chat|private|mediation>", "切换形态"),
    Command("/as", "<A|B>", "切换身份（开发调试用）"),
    Command("/mem", "<list|scope>", "列出可见记忆 / 显示本次允许范围与召回来源"),
    Command("/forget", "<id>", "删除一条记忆"),
    Command("/moderate", "[join <短码>|submit <文本>|resume]", "调解会话"),
    Command("/carry", "[send <文本>]", "转达账本：看 AI 替你带过什么 / 请求带一句"),
    Command("/persona", "[<性格>]", "查看 / 切换 AI 的性格"),
    Command("/impressions", "[deny <主题词>]", "查看我对对方的印象 / 否认一条"),
    Command("/episodes", "[<关键词>|rm <id>]", "翻我过去聊过的话题段（原文）"),
    Command("/drill", "", "看最近一次分级下钻的留痕（停在哪一层、为什么）"),
    Command("/privacy", "[on|off]", "AI 能不能用你私下说过的事（默认开）"),
    Command("/hints", "[rm <id>]", "我发出去的隐蔽提示（收到的看不到内容）"),
    Command("/observe", "[on|off|approve <id>|discard <id>]",
            "观察模式：先不真的发出去，给人看过再放行"),
    Command("/report", "[<轮数>]", "最近几轮的去向记录与状态"),
    Command("/date", "[on [分钟]|off]", "约会模式：临时提权、限时共享、结束还原"),
    Command("/device", "[clear|share on|off|list|<项> on|off]",
            "AI 从设备上看到了什么；share = 让 TA 看到我的行程数据"),
    Command("/history", "[<轮数>]", "看当前会话的最近几轮对话"),
    Command("/sessions", "", "列出所有会话"),
    Command("/new", "[<名字>]", "新建一个会话（旧的留着，可 /resume 回去）"),
    Command("/resume", "<会话id>", "切回某个会话，继续聊"),

    Command("/confirm",
            "<yes|no> [--private|--shared] [--type 约定] [--text 新说法]",
            "日记卡片：确认 / 拒绝 / 改级别 / 改性质 / 改描述"),
    Command("/diary", "[rm <序号>|edit <序号> <新说法>]",
            "我确认过的记录（可改可删）"),
    Command("/quit", "", "退出"),
]


class Repl:
    # 喂给模型的最近几轮对话。
    # 6 轮 = 12 条消息，是「上下文够用」与「提示词别太长」之间的折中。
    # 要更多轮、或要做摘要压缩，是第 13 章 P4 的事。
    HISTORY_TURNS = 6

    def __init__(self, app: App, *, ui: PixelUI | None = None) -> None:
        self.app = app
        self.chair = app.chair
        self.pending: list = []
        # 流式输出：已经逐字打出去的正文。
        # 回复正文是从输出队列 flush 出来的，所以流式打过之后要**去重**，
        # 否则同一段话会显示两遍。
        self._streamed: list[str] = []
        self._streaming = False
        # 取消信号：Ctrl-C -> 中止当前轮。
        #
        # 注意：**用户又发一句话不再中止当前轮**——
        # 那句话进队列排队（见 _on_input_line）。
        # 「不打断回答」是产品决定：让 AI 说完整，
        # 比让用户重说一句更值钱。
        self._cancel = threading.Event()
        # 这一轮还在跑吗。
        self._busy = False
        # 打字机：模型产出与界面显示分成两条速率。
        #
        # 为什么要分开：模型生成比人读快几十倍。
        # 按生成速度直接打，打完用户还没读完，后台已经闲着了；
        # 他读完再输入下一句，那一句要重新等一次完整生成。
        # 慢一点打，后台就一直有余量——
        # 用户在这段时间里把下一句说了，后台立刻开始下一轮。
        self._tw = Typewriter(cps=18.0, on_write=self._tw_begin,
                              on_idle=self._tw_idle)
        # 提示符打出来过没有（用户按下回车就把它消费掉了）。
        self._prompt_shown = False
        # 后台读输入。
        self._reader = _InputReader()
        self._reader.on_line = self._on_input_line
        # 终端动效。
        #
        # **它是可选的**：关掉 / 不是 TTY / 不支持 ANSI 时，
        # PixelUI 自己会变成空操作，一个字符都不输出。
        # 所以脚本、管道、重定向都不受影响。
        self.ui = ui if ui is not None else PixelUI(
            enabled=getattr(app.cfg.ui, "enabled", True),
            fps=getattr(app.cfg.ui, "fps", 14.0),
            color=getattr(app.cfg.ui, "color", True))

    # ---------- 输出 ----------

    def _on_event(self, ev) -> None:
        """回合里的事件：动效走 UI，流式正文直接打印。"""
        self.ui.handle_event(ev)
        if not isinstance(ev, dict):
            return
        kind = ev.get("kind")
        if kind == "reset":
            # 这一轮的输出被判废了（回复没通过形态闸门）：
            # 把已经打出来的半截擦掉，把动效叫回来。
            self._erase_streamed()
            return
        if kind != "delta":
            return
        t = ev.get("text") or ""
        if not t:
            return
        if not self._streaming:
            self._streaming = True
        self._streamed.append(t)
        # **进缓冲，不直接打**——
        # 显示速度由渲染线程决定，不由模型决定。
        self._tw.push(t)

    def _erase_streamed(self) -> None:
        """这一轮的输出作废：没打出去的丢掉，打出去的擦掉。

        两边都要处理——
        只擦不丢，用户会看到作废的半截后面又接上新内容；
        只丢不擦，屏幕上会留着一段没人解释的残句。
        """
        if not self._streamed and not self._tw.pending():
            return
        self._tw.clear()
        self._streamed = []
        self._streaming = False
        self.ui.start()

    # ---------- 打字机 ----------
    def _tw_begin(self) -> None:
        """渲染线程第一次真正写字之前：动效让位。

        动效与正文抢同一行——谁后写谁盖谁。
        """
        self.ui.stop()

    def _tw_idle(self) -> None:
        """缓冲清空了：把提示符打回来。

        提示符由**渲染线程**打，不是在主循环里打——
        主循环打完上一轮就去等输入了，
        那时候字可能还没打完，提示符会和回复抢同一行。
        """
        if self._busy:
            return
        # 缓冲里还有字的时候不能打提示符——
        # 它会插进回复中间。
        if self._tw.busy():
            return
        self._print_prompt()

    def _print_prompt(self) -> None:
        if self._prompt_shown:
            return
        # 输入队列里还排着话 -> 用户已经说完了，在等回答。
        # 这时候打提示符是多余的（而且会插进回复中间）。
        try:
            if not self._reader.q.empty():
                return
        except Exception:
            pass
        self._prompt_shown = True
        sys.stdout.write(PROMPT)
        sys.stdout.flush()

    def _flush(self) -> None:
        """把引擎输出队列里的内容推进渲染缓冲。

        走的是同一条缓冲——所以它和流式增量**顺序一致**，
        不会出现在还没打完的回复前面。
        """
        for block in self.chair.drain():
            if self._streamed and block.strip() == "".join(self._streamed).strip():
                # 已经流式推进缓冲了，别再推一遍；只补一个换行。
                self._tw.push("\n")
                continue
            self._tw.push(block + "\n")
        self._streamed = []
        self._streaming = False

    def _on_input_line(self, line: str) -> None:
        """读到一行输入时的回调。

        这一轮还在跑 -> 用户又说了话 -> **不打断**，让它排队。
        上一轮生成一结束就处理这句；那时显示可能还在追，
        但答案已经在那儿了。

        为什么不是「插队」：插队要把上一轮作废——
        上一轮已经生成的半截白花，模型那几秒也白花，
        而且用户会看到一段说到一半的话被抹掉。
        排队不浪费任何东西，顺序还是用户说的顺序。

        取消留给 Ctrl-C（明确的用户动作），见主循环。
        """
        return

    def _say(self, text: str) -> None:
        print(text)

    def _log_error(self, exc: Exception, line: str = "") -> None:
        """把异常留痕，但不刷屏。

        不留痕的话，终端上只看到一句「没能接住」，
        事后完全查不出是哪一步坏的。
        """
        try:
            log = getattr(self.app, "span_log", None)
            if log is None:
                return
            from tc.core.protocol import Span
            log.write(Span(
                name="cli_error",
                attributes={"error": type(exc).__name__,
                            "detail": str(exc)[:200],
                            "line": (line or "")[:80]},
                status="error", duration_ms=0.0))
        except Exception:
            pass

    # ---------- 主循环 ----------

    def run(self) -> int:
        info = self.app.startup()
        print(f"{self.chair.name} · 终端    你是 {self.app.user}")
        print()
        for line in _role_lines(self.chair, self.app.mode):
            print(line)
        print()
        print("  记忆索引已就绪"
              f"（新建 {info.get('rebuilt', 0)} 条，复用 {info.get('skipped', 0)} 条）")
        print("  直接说话就行，不用敲命令。"
              "/help 看命令表 · /ai 看它的设定 · /persona 换它的人格")
        print()
        self._reader.start()
        self._tw.start()
        while True:
            self._flush()
            try:
                line = self._reader.get()
            except KeyboardInterrupt:
                # Ctrl-C 在主线程：这是**明确的**取消动作——
                # 停掉当前轮、清空排队的话、退出。
                # （用户又发一句话不走这条路，那叫排队。）
                self._cancel.set()
                print()
                return 0
            if line is None:
                # 输入流结束了（EOF / 管道读完）。
                self._tw.drain(timeout=2.0)
                print()
                return 0
            # 用户按下回车 = 提示符被消费了。
            self._prompt_shown = False
            try:
                code = self.dispatch(line)
            except Exception as e:
                # 命令也可能是任何一段代码崩了。
                # 终端要活着——它是研发的窗口，死了就得重开。
                self._say(f"（这条没能处理完：{type(e).__name__}）")
                self._log_error(e, line)
                code = 0
            if code == 0 and line.strip() in ("/quit", "/q"):
                self._tw.drain(timeout=3.0)
                self._tw.stop()
                return 0

    # ---------- 分发 ----------

    def dispatch(self, line: str) -> int:
        line = line.strip()
        if not line:
            return 0
        if not line.startswith("/"):
            return self._chat(line)
        parts = line.split(None, 1)
        cmd = parts[0]
        arg = parts[1].strip() if len(parts) > 1 else ""

        handlers = {
            "/help": self._help,
            "/status": self._status,
        "/ai": self._ai,
            "/mode": self._mode,
            "/as": self._as,
            "/mem": self._mem,
            "/forget": self._forget,
            "/moderate": self._moderate,
                "/confirm": self._confirm,
            "/carry": self._carry,
            "/persona": self._persona,
            "/impressions": self._impressions,
            "/episodes": self._episodes,
            "/drill": self._drill,
            "/privacy": self._privacy,
            "/hints": self._hints,
            "/observe": self._observe,
            "/report": self._report,
            "/device": self._device,
            "/date": self._date,
            "/history": self._history,
            "/sessions": self._sessions,
            "/new": self._new,
            "/resume": self._resume,
            "/diary": self._diary,
            "/quit": lambda a: 0,
            "/q": lambda a: 0,
        }
        handler = handlers.get(cmd)
        if handler is None:
            return self._unknown(cmd)
        try:
            return handler(arg)
        except ValueError as e:
            self._say(f"参数错误：{e}")
            return 1
        except KeyError as e:
            self._say(f"找不到：{e}")
            return 2
        except MediationProtocolError as e:
            self._say(f"协议拒绝：{e}")
            return 2

    def _unknown(self, cmd: str) -> int:
        self._say(f"未知命令 {cmd}，输入 /help 看命令表")
        return 1

    def _help(self, arg: str = "") -> int:
        self._say("命令表：")
        for c in COMMANDS:
            self._say(f"  {c.name:<28} {c.desc}")
        return 0

    # ---------- 状态 ----------

    def _ai(self, arg: str = "") -> int:
        """看这个 AI 的完整设定。"""
        self._say(f"{self.chair.name} 的设定")
        self._say("")
        for line in _role_lines(self.chair, self.app.mode):
            self._say(line)
        self._say("")
        self._say("换人格：/persona gentle | cold | energetic | default")
        self._say("换形态：/mode chat | private | mediation")
        return 0

    def _status(self, arg: str = "") -> int:
        chair = self.chair
        info = chair.describe()
        self._say(f"用户 {self.app.user} · 形态 {self.app.mode}")
        self._say(f"允许读取：{sorted(chair.context().allowed_scopes)}")
        models = []
        if info.get("remote_model"):
            models.append(f"远端 {info['remote_model']}")
        if info.get("local_model"):
            models.append(f"本地 {info['local_model']}")
        self._say("模型：" + (" · ".join(models) if models else "没有模型端点"))
        self._say(f"嵌入 {info['embedder']} · 索引目录 {info['index_root']}")
        self._say("")
        self._say(f"它是 {getattr(self.chair.persona, 'name', '默认')}"
                   " —— 关系辅助型 AI 伴侣（/ai 看完整设定）")
        return 0

    def _mode(self, arg: str = "") -> int:
        self.app.switch_mode(arg)
        self._say(f"形态已切换为 {arg}；允许读取 "
                  f"{sorted(self.chair.context().allowed_scopes)}")
        return 0

    def _as(self, arg: str = "") -> int:
        self.app.switch_user(arg)
        self._say(f"身份已切换为 {arg}")
        return 0

    # ---------- 记忆 ----------

    def _mem(self, arg: str = "") -> int:
        chair = self.chair
        if arg == "scope":
            ctx = chair.context()
            items = chair.memory.list()
            counts = {s: 0 for s in ctx.allowed_scopes}
            for it in items:
                counts[it.scope] = counts.get(it.scope, 0) + 1
            self._say(f"当前允许读取：{sorted(ctx.allowed_scopes)}")
            for s in sorted(ctx.allowed_scopes):
                self._say(f"  {s}: {counts.get(s, 0)} 条")
            return 0
        if arg in ("", "list"):
            items = chair.memory.list()
            for it in items:
                self._say(f"[{it.scope}] ({it.fact_type}) {it.text}"
                          f"   id={it.content_hash}")
            self._say(f"共 {len(items)} 条（只显示当前形态允许读取的层）")
            return 0
        if arg == "export":
            # 导出 = 把自己的数据带走。
            # 导出包里每一条都是**原文**（不是向量、不是行号）。
            bundle = chair.memory.export_all()
            out = Path(self.app.cfg.root) / "state" / "memory-export.json"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(bundle, ensure_ascii=False, indent=2),
                           encoding="utf-8")
            counts = bundle.get("counts") or {}
            self._say(f"已导出：{out}")
            self._say("  " + "  ".join(f"{k}: {v} 条" for k, v in counts.items()))
            self._say("  （记忆原文、话题段、提示、会话列表）")
            return 0
        if arg == "wipe":
            # 彻底删除是不可逆的，要用户明确说一次。
            self._say("这会删掉你的记忆、话题段、提示与会话记录，且不可撤销。")
            self._say("确认请敲：/mem wipe yes")
            return 1
        if arg == "wipe yes":
            rep = chair.memory.wipe()
            total = sum(s.get("entries", 0) for s in rep.get("scopes", []))
            files = sum(s.get("files", 0) for s in rep.get("scopes", []))
            self._say(f"已删除：记忆 {total} 条（{files} 个文件）、"
                      f"话题段 {sum(s.get('episodes', 0) for s in rep['scopes'])}、"
                      f"提示 {sum(s.get('hints', 0) for s in rep['scopes'])}、"
                      f"会话文件 {rep.get('session_files', 0)}")
            return 0
        self._say("用法：/mem list | /mem scope | /mem export | /mem wipe yes")
        return 1

    def _forget(self, arg: str = "") -> int:
        if not arg:
            self._say("用法：/forget <id>（id 从 /mem list 得到）")
            return 1
        scope = self.chair.memory.forget(arg)
        if not scope:
            self._say("没有找到这条记忆")
            return 1
        self._say(f"已删除（{scope} 索引已重建）")
        return 0

    # ---------- 调解 ----------

    def _moderate(self, arg: str = "") -> int:
        chair = self.chair
        parts = arg.split(None, 1)
        action = parts[0] if parts else ""
        rest = parts[1].strip() if len(parts) > 1 else ""

        if action == "":
            info = chair.mediation.create([self.app.user])
            self._say(f"已创建调解会话，短码 {info.session_id.upper()}"
                      f"（把它告诉对方：/moderate join {info.session_id.upper()}）")
            self._say("提交你的陈述：/moderate submit <文本>")
            return 0

        if action == "join":
            info = chair.mediation.join(rest, self.app.user)
            self._say(f"已加入会话 {info.session_id}")
            return 0

        if action == "submit":
            cur = chair.mediation.current()
            if cur is None:
                self._say("先 /moderate join <短码> 或用 /moderate 创建会话")
                return 2
            info = chair.mediation.submit(cur.session_id, self.app.user, rest)
            self._say("已提交。等待对方提交。" if info.phase == "COLLECTING"
                      else "双方都已提交，正在生成翻译…")
            if info.phase == "COLLECTED":
                self._do_translate(info.session_id)
            return 0

        if action == "resume":
            cur = chair.mediation.current()
            if cur is None:
                self._say("没有可恢复的会话")
                return 2
            info = chair.mediation.advance(cur.session_id)
            self._say(f"会话阶段：{info.phase}")
            if info.phase == "COLLECTED":
                self._do_translate(info.session_id)
            return 0

        self._say("用法：/moderate [join <短码>|submit <文本>|resume]")
        return 1

    def _do_translate(self, session_id: str) -> None:
        chair = self.chair
        try:
            res = chair.mediation.translate(session_id, user=self.app.user)
        except MediationProtocolError as e:
            self._say(f"协议拒绝：{e}")
            return
        self._say("")
        self._say(res.for_user(self.app.user))
        if res.degraded:
            self._say(f"（这次没能给出完整翻译：{res.reason}）")
        self._say("")

    # ---------- 状态与反馈 ----------

    def _carry(self, arg: str = "") -> int:
        """转达账本。

        /carry            -> 我转出去的 + 送到我这里来的
        /carry send <文本> -> 请求把这句话带给对方（改写 + 审稿 + 记账）
        """
        chair = self.chair
        arg = (arg or "").strip()
        if arg.startswith("send"):
            body = arg[4:].strip()
            if not body:
                self._say("用法：/carry send <想带过去的话>")
                return 1
            rec = chair.carry.request(body, user=self.app.user)
            if not rec.ok:
                self._say(f"没能带过去：{rec.reason}")
                return 2
            self._say(f"记下了，会用这句送达 TA：{rec.text}")
            self._say("（原话留在你自己的私密层；送达前可以 /carry 撤回）")
            return 0

        outgoing = chair.carry.list(user=self.app.user, incoming=False)
        incoming = chair.carry.list(user=self.app.user, incoming=True)
        self._say("—— 我转出去的 ——")
        if not outgoing:
            self._say("（还没有）")
        for c in outgoing:
            self._say(f"[{c.state}] -> {c.recipient}：{c.text}"
                      f"   id={c.id}")
        self._say("—— 送到我这里来的 ——")
        if not incoming:
            self._say("（还没有）")
        for c in incoming:
            self._say(f"[{c.state}]：{c.text}   id={c.id}")
        return 0

    def _persona(self, arg: str = "") -> int:
        """查看 / 切换性格。

        /persona          列出全部性格与当前
        /persona <key>    切换
        """
        arg = (arg or "").strip()
        if not arg:
            cur = self.chair.persona
            self._say("可选性格：")
            for p in self.chair.list_personas():
                mark = "  <- 当前" if p.key == cur.key else ""
                self._say(f"  {p.key:<18}{p.name:<8}{p.desc}{mark}")
            self._say(f"当前：{cur.name}（{cur.desc}）")
            self._say("切换：/persona <性格>")
            return 0
        try:
            p = self.chair.set_persona(arg)
        except KeyError as e:
            self._say(f"参数错误：{e}")
            return 1
        self._say(f"性格已切换为「{p.name}」（{p.desc}）")
        return 0

    def _impressions(self, arg: str = "") -> int:
        """查看 / 否认印象。

        /impressions                列出当前用户的全部印象
        /impressions <主题词>       看某条印象的详情与证据
        /impressions deny <主题词>  否认一条印象（用户的否认权最高）
        """
        arg = (arg or "").strip()
        if arg.startswith("deny"):
            key = arg[4:].strip()
            if not key:
                self._say("用法：/impressions deny <主题词>")
                return 1
            try:
                imp = self.chair.deny_impression(key)
            except KeyError as e:
                self._say(f"找不到：{e}")
                return 2
            self._say(f"已否认「{imp.key}」，它不会再影响 AI 的判断。")
            self._say(f"原表述：{imp.statement}")
            return 0

        imps = self.chair.list_impressions()
        if not imps:
            self._say("还没有印象。")
            self._say("印象需要反复出现的证据才成立——一次性情绪不算。")
            return 0
        # 状态给中文名：终端是给人看的。
        label = {"active": "生效", "tentative": "证据不足（暂不生效）",
                 "stale": "已变淡（自动退场）", "superseded": "已被新版本取代",
                 "denied": "已否认（你否认过，不再使用）"}
        if not arg:
            self._say("我对对方的印象（软判断，会随时间变淡、可以被推翻）：")
            for i in imps:
                self._say(f"  [{i.key}] {i.statement}")
                self._say(f"      置信 {i.confidence:.2f} · "
                          f"{label.get(i.status, i.status)} · "
                          f"证据 {len(i.evidence)} 条")
            self._say("详情：/impressions <主题词>　否认：/impressions deny <主题词>")
            return 0

        for i in imps:
            if i.key == arg:
                self._say(f"[{i.key}] {i.statement}")
                self._say(f"  状态 {label.get(i.status, i.status)}　"
                          f"置信 {i.confidence:.2f}　"
                          f"建立于 {i.first_asserted[:10]}")
                self._say(f"  证据（{len(i.evidence)} 条）：")
                for e in i.evidence:
                    self._say(f"    - {e.observed_at}　{e.ref}")
                return 0
        self._say(f"没有这个主题词的印象：{arg}")
        return 2

    def _episodes(self, arg: str = "") -> int:
        """翻话题段（L3 情景层）。

        /episodes                列出最近的话题段
        /episodes <关键词>       检索并显示原文
        /episodes rm <段id>     删掉一段
        """
        arg = (arg or "").strip()
        if arg.startswith("rm "):
            eid = arg[3:].strip()
            if not eid:
                self._say("用法：/episodes rm <段id>")
                return 1
            if self.chair.delete_episode(eid):
                self._say("已删除。")
                return 0
            self._say("找不到这一段。")
            return 2
        eps = self.chair.list_episodes(query=arg)
        if not eps:
            if arg:
                self._say(f"没有关于「{arg}」的对话段。")
            else:
                self._say("还没有话题段（聊过几轮就会出现）。")
            return 0
        if not arg:
            self._say("最近的话题段：")
            for e in eps[-10:]:
                topic = e.topic or "（没话题）"
                self._say(f"  {e.started_at[:16]} · {topic} · "
                          f"{len(e.turns)} 条话 · {e.id}")
            self._say("看原文：/episodes <关键词>")
            return 0
        for e in eps:
            topic = e.topic or "（没话题）"
            self._say(f"[{e.started_at[:16]} · {topic}]")
            for t in e.turns:
                who = "我" if t.role == "user" else "AI"
                self._say(f"  {who}：{t.text}")
        return 0

    def _drill(self, arg: str = "") -> int:
        """看最近一次分级下钻的留痕。

        「可解释比聪明重要」：不留痕，就没法判断检索策略是不是合理。
        """
        last = self.chair.drill_trace()
        if last is None or not last.trace:
            self._say("还没有检索记录。")
            return 0
        self._say(f"最近一次下钻：{last.summary()}")
        for t in last.trace:
            self._say(f"  {t.level}：{t.hits} 条，{t.tokens} tok，"
                      f"新增 {t.new_tokens} tok，增益 {t.gain:.2f}"
                      + (f"，停在：{t.stop}" if t.stop else ""))
        self._say(f"  累计 {last.total_tokens} tok，停止原因：{last.stop_reason}")
        return 0

    def _privacy(self, arg: str = "") -> int:
        """看 / 切「AI 能不能用你私下说过的事」。

        说清楚它到底管什么：
            它**不是**「你的话会不会出网」——
            你当面跟 AI 说的话本来就要给模型（模型得看到才能回）。
            它也不是「对方会不会看到」——
            那由层的硬隔离保证（对方永远读不到你的私密层）。

            它管的是：**AI 能不能翻出你私下说过的事来回应你**。
            关掉它，检索只拿共享层的记忆（双方都知道的事）。
        """
        arg = (arg or "").strip().lower()
        if arg in ("on", "off"):
            state = self.chair.set_cloud_private(arg == "on")
            self._say("已开启：AI 会用到你私下说过的事。" if state
                      else "已关闭：AI 只用双方都知道的事，私下说过的话它翻不出来。")
            return 0
        if arg:
            self._say("用法：/privacy [on|off]")
            return 1
        state = bool(getattr(self.chair, "cloud_private", False))
        self._say("当前：" + ("开 —— AI 会用到你私下说过的事"
                            if state else "关 —— AI 只用双方都知道的事"))
        self._say("（这不影响跨用户隔离：对方永远读不到你的私密层）")
        self._say("切换：/privacy on  或  /privacy off")
        return 0

    # ---------- 隐蔽提示 ----------
    def _hints(self, arg: str = "") -> int:
        """看我发出去的隐蔽提示。

        **只显示发出去的。**
        收到的提示不显示内容——收到了也不该知道自己被提示了什么，
        那是这个能力成立的前提。
        """
        arg = (arg or "").strip()
        if arg.startswith("rm "):
            hid = arg[3:].strip()
            if not hid:
                self._say("用法：/hints rm <id>")
                return 1
            if self.chair.delete_hint(hid):
                self._say("撤掉了。")
                self._say("（如果对方已经收进池子了，那撤不回来。）")
                return 0
            self._say("没有这一条提示。")
            return 2
        # 提示是在后台生成的（不占用户等回复的时间），
        # 所以先等它一小会儿——不然用户刚说完话就查，多半查不到。
        pending = not self.chair.wait_for_hints(timeout=3.0)
        hints = self.chair.list_hints()
        if not hints:
            if pending:
                self._say("提示还在生成中，过一会儿再看看。")
                return 0
            self._say("还没有发出去的提示。")
            self._say("提示是：与对方有关、而且对方不知道会吃亏的事。")
            self._say("AI 判断得出这种时候，才会写一条。")
            return 0
        self._say("我发出去的提示（对方看不到这些内容）：")
        for h in hints:
            mark = {"ready": "待用", "used": "已用"}.get(h.status, h.status)
            tag = getattr(h, "label_name", "") or "未分类"
            self._say(f"  [{mark}·{tag}] {h.text}")
            self._say(f"      {h.created_at[:16]} · 给 {h.to_scope[-1]} · id={h.id}")
        self._say("撤掉一条：/hints rm <id>")
        return 0

    # ---------- 观察模式 ----------
    def _observe(self, arg: str = "") -> int:
        """观察模式：先不真的发出去，给人看过再放行。

        /observe                看状态与箱子里有什么
        /observe on|off         开 / 关
        /observe approve <id>   放行（真的送出去）
        /observe discard <id>   丢掉
        """
        arg = (arg or "").strip()
        low = arg.lower()
        if low in ("on", "off"):
            state = self.chair.set_observe(low == "on")
            self._say("观察模式已开启：会照常生成、照常过审稿，但不真的投递。"
                      if state else
                      "观察模式已关闭：一切照常投递。")
            return 0
        if low.startswith("approve "):
            iid = arg[8:].strip()
            try:
                item = self.chair.approve_observed(iid)
            except KeyError as e:
                self._say(f"找不到：{e}")
                return 2
            self._say(f"已放行：{item.text}")
            return 0
        if low.startswith("discard "):
            iid = arg[9:].strip()
            try:
                item = self.chair.discard_observed(iid)
            except KeyError as e:
                self._say(f"找不到：{e}")
                return 2
            self._say(f"已丢掉：{item.text}")
            return 0
        if arg:
            self._say("用法：/observe [on|off|approve <id>|discard <id>]")
            return 1

        on = self.chair.observe_enabled()
        self._say("观察模式：" + ("开 —— 会生成但不投递" if on else "关 —— 一切照常"))
        items = self.chair.list_observed(state="observed")
        if not items:
            self._say("箱子里是空的。")
            return 0
        self._say("箱子里等着看的东西：")
        for i in items:
            self._say(f"  [{i.kind}] {i.text}")
            self._say(f"      {i.created_at[:16]} · id={i.id}")
        self._say("放行：/observe approve <id>　丢掉：/observe discard <id>")
        return 0

    # ---------- 约会模式 ----------
    def _date(self, arg: str = "") -> int:
        """约会模式：双方都知道的限时共享。

        开启时系统**临时提升**那些权限，
        结束时**恢复到用户原本的设置**——
        「结束」和「还原」是两件事，这里分开记。
        """
        arg = (arg or "").strip().lower()
        if arg.startswith("on"):
            rest = arg[2:].strip()
            minutes = 180
            if rest:
                try:
                    minutes = max(1, int(rest))
                except ValueError:
                    self._say("用法：/date on [分钟]")
                    return 1
            s = self.chair.start_date_mode(minutes=minutes)
            self._say(f"约会模式开启（{minutes} 分钟内有效，双方都看得见）。")
            self._say("系统会临时提升定位等权限；结束时**恢复到你原本的设置**。")
            return 0
        if arg == "off":
            s = self.chair.end_date_mode()
            if s is None:
                self._say("现在没有进行中的约会模式。")
                return 1
            self._say("约会模式已结束。")
            pending = self.chair.date_mode_pending_restore()
            if pending:
                self._say("（权限还在等系统还原——还原完成前不许说「已经还原」。）")
            return 0
        s = self.chair.date_mode()
        pending = self.chair.date_mode_pending_restore()
        if s is None:
            self._say("现在没有进行中的约会模式。")
        else:
            self._say(f"约会模式进行中（{s.initiator} 发起，{s.partner} 参与）。")
            self._say(f"  到期：{s.expires_at[:19]}")
        if pending:
            self._say(f"注意：有 {len(pending)} 个已结束但**权限还没还原**的会话。")
        return 0

    # ---------- 设备观察 ----------
    def _device(self, arg: str = "") -> int:
        """看 AI 从设备上知道了什么。

        这一条是**产品承诺的一部分**，不是设置项：
        位置数据的敏感度比对话内容高一个量级，
        所以「AI 知道什么」必须随时能查、能删。
        """
        arg = (arg or "").strip().lower()
        store = getattr(self.chair.storage, "observations", None)
        if store is None:
            self._say("当前环境没有接入设备观察。")
            return 0
        if arg == "clear":
            n = store.clear(self.app.user)
            self._say(f"删掉了 {n} 份设备观察记录。")
            return 0
        if arg.startswith("share"):
            from tc.memory.observation import (SHARE_FIELDS,
                                              SHARE_FIELD_LABELS)
            rest = arg[5:].strip().lower()
            if rest in ("on", "off"):
                on = self.chair.set_device_share(rest == "on")
                self._say("已开启：TA 那边能看到你共享的那几项。"
                          if on else
                          "已关闭：你的行程数据不会出现在 TA 那边。")
                self._say("（共享的数据**只能调整语气与提议**，"
                          "不会被当成「我刚发现的事」讲出来。）")
                return 0
            if not rest or rest == "list":
                self._say("共享我的定位数据："
                          + ("开" if self.chair.device_share() else "关"))
                fields = self.chair.device_share_fields()
                for f in SHARE_FIELDS:
                    mark = "开" if f in fields else "关"
                    self._say(f"  [{mark}] {SHARE_FIELD_LABELS.get(f, f)}  ({f})")
                self._say("开关某一项：/device share <名字> on|off")
                self._say("（地点那一项默认关——它不是冗余，是新增住址级视野。）")
                return 0
            parts = rest.split()
            if len(parts) == 2 and parts[1] in ("on", "off"):
                try:
                    self.chair.set_device_share_field(parts[0],
                                                     parts[1] == "on")
                except KeyError as e:
                    self._say(f"参数错误：{e}")
                    return 1
                self._say(f"{SHARE_FIELD_LABELS.get(parts[0], parts[0])}："
                          + ("开" if parts[1] == "on" else "关"))
                return 0
            self._say("用法：/device share [on|off|list|<名字> on|off]")
            return 1
        if arg == "view":
            import json
            from tc.memory.observation import SHARE_FIELD_LABELS
            view = self.chair.observation_view()
            self._say("—— 对方能看到我的（按我开的小权限裁剪）——")
            mine = view.get("my_share", {}).get("view", {})
            for d in mine.get("days", []):
                bits = []
                if "driving_km" in d:
                    bits.append(f"里程 {d['driving_km']} 公里")
                if "outings" in d:
                    bits.append(f"出门 {d['outings']} 次")
                if "out_at" in d:
                    bits.append(f"出门 {str(d['out_at'])[11:16]}")
                if "home_at" in d:
                    bits.append(f"到家 {str(d['home_at'])[11:16]}")
                if "longest_stay_min" in d:
                    bits.append(f"最长停留 {d['longest_stay_min']} 分钟")
                if "map" in d:
                    segs = d["map"].get("segments", [])
                    bits.append(f"地图 {len(segs)} 段")
                self._say(f"  {d['date']}  " + (" · ".join(bits) if bits else "—"))
            self._say("（这就是对方界面上能看到的东西。）")
            self._say("完整结构：")
            self._say(json.dumps(view, ensure_ascii=False, indent=2)[:2000])
            return 0
        if arg:
            self._say("用法：/device [clear|view|share on|off]")
            return 1
        self._say(f"AI 从设备上知道的（{self.app.user}）：")
        days = store.days(self.app.user, limit=7)
        if not days:
            self._say("  （还没有采集到数据）")
            self._say("采集器还没接上——这一层现在只有数据结构。")
            return 0
        for d in days:
            bits = []
            if d.driving_km:
                bits.append(f"开车 {d.driving_km} 公里")
            if d.trips:
                bits.append(f"出门 {d.trips} 次")
            if d.out_at:
                bits.append(f"出门 {str(d.out_at)[11:16]}")
            if d.home_at:
                bits.append(f"到家 {str(d.home_at)[11:16]}")
            self._say(f"  {d.date}  " + (" · ".join(bits) if bits else "—"))
        shared = self.chair.device_share()
        self._say(f"TA 共享给我的行程：{'有' if self.chair.device_share() else '没有'}")
        self._say("（我让 TA 看到我的行程：" + ("开" if shared else "关") + "）")
        self._say("删掉：/device clear　开关：/device share on|off")
        return 0

    # ---------- 结构化报告 ----------
    def _report(self, arg: str = "") -> int:
        """看最近几轮的去向记录与状态。

        「可解释比聪明重要」：这一句话最后去了哪里，
        必须能一眼看见。
        """
        n = 8
        if (arg or "").strip():
            try:
                n = max(1, int(arg.strip()))
            except ValueError:
                self._say("用法：/report [轮数]")
                return 1
        # 提示的报告是后台写的，等一小会儿。
        self.chair.wait_for_hints(timeout=1.5)
        reports = self.chair.reports(limit=n)
        if not reports:
            self._say("还没有记录。")
            return 0
        label = {"progress": "推进中", "waiting": "在等", "ready": "好了",
                 "blocked": "被挡住", "failed": "出错", "dropped": "丢弃"}
        for r in reports:
            self._say(f"[{label.get(r.status, r.status)}] {r.created_at[:19]}"
                      f" · {r.user}/{r.mode}")
            if r.summary:
                self._say(f"   {r.summary}")
            for rt in r.routes:
                self._say(f"   - {rt.target} · {rt.status}"
                          + (f" · {rt.scope}" if rt.scope else "")
                          + (f" · {rt.reason}" if rt.reason else ""))
            if r.reason:
                self._say(f"   （{r.reason}）")
        return 0

    def _history(self, arg: str = "") -> int:
        """看当前会话的最近几轮对话。"""
        n = 10
        if arg.strip():
            try:
                n = max(0, int(arg.strip()))
            except ValueError:
                self._say("用法：/history [轮数]")
                return 1
        sid = self.chair.current_session()
        recs = self.chair.log.read(sid, mode=self.app.mode)
        turns = []
        i = 0
        while i + 1 < len(recs):
            if recs[i].get("role") == "user" and recs[i + 1].get("role") == "assistant":
                turns.append((recs[i].get("text", ""), recs[i + 1].get("text", "")))
                i += 2
            else:
                i += 1
        if not turns:
            self._say(f"会话 {sid} 还没有对话记录")
            return 0
        shown = turns[-n:] if n > 0 else []
        self._say(f"会话 {sid}（{self.app.mode} 形态，共 {len(turns)} 轮）")
        for u, a in shown:
            self._say(f"  你：{_one_line(u)}")
            self._say(f"  AI：{_one_line(a)}")
        return 0

    def _sessions(self, arg: str = "") -> int:
        """列出所有会话。"""
        items = self.chair.list_sessions()
        if not items:
            self._say("还没有任何会话")
            return 0
        cur = self.chair.current_session()
        self._say(f"会话（当前：{cur}）")
        for s in items:
            mark = "  <- 当前" if s["id"] == cur else ""
            when = _local_time(s.get("updated_at") or "")
            self._say(f"  {s['id']:<26}{s['turns']} 轮   {when}{mark}")
        self._say("切换：/resume <会话id>（可以只写前缀）")
        return 0

    def _new(self, arg: str = "") -> int:
        """新建一个会话。旧的留着，随时 /resume 回去。"""
        sid = self.chair.new_session(arg.strip() or None)
        self._say(f"新会话 {sid}。之前的对话还在，/sessions 可以看到。")
        return 0

    def _resume(self, arg: str = "") -> int:
        """切回某个会话，继续聊。"""
        want = arg.strip()
        if not want:
            self._say("用法：/resume <会话id>")
            return 1
        items = self.chair.list_sessions()
        ids = [s["id"] for s in items]
        if want in ids:
            sid = want
        else:
            hits = [i for i in ids if i.startswith(want)]
            if len(hits) == 1:
                sid = hits[0]
            elif len(hits) > 1:
                self._say("匹配到多个会话：")
                for h in hits:
                    self._say(f"  {h}")
                return 1
            else:
                self._say(f"没有匹配「{want}」的会话")
                return 2
        self.chair.resume_session(sid)
        recs = self.chair.log.read(sid, mode=self.app.mode)
        turns = sum(1 for r in recs if r.get("role") == "user")
        self._say(f"已切到会话 {sid}（{turns} 轮）。继续聊就行，AI 记得前面的。")
        return 0

    def _confirm(self, arg: str = "") -> int:
        """处理日记卡片。

        用法：
            /confirm yes                   按卡片上的提议记下来
            /confirm yes shared            记下来，并且双方都知道
            /confirm yes private           记下来，只有自己知道
            /confirm yes --type 约定        改类型再记
            /confirm yes --text 新的说法    改内容再记
            /confirm no                    不记
        """
        if not self.pending:
            self._say("没有待确认的记忆")
            return 2
        arg = (arg or "").strip()
        if not arg:
            self._say_card()
            return 1
        parts = arg.split()
        head = parts[0]
        if head not in ("yes", "no", "是", "否"):
            self._say("用法：/confirm yes 或 /confirm no")
            self._say("也可以加选项：--private / --shared / "
                      "--level 隐私|公开 / --type 约定 / --text 新说法")
            return 1
        level = None
        new_text = None
        new_type = None
        i = 1
        while i < len(parts):
            tok = parts[i]
            if tok in ("--shared", "shared"):
                level = LEVEL_SHARED
            elif tok in ("--private", "private"):
                level = LEVEL_PRIVATE
            elif tok in ("--level", "level") and i + 1 < len(parts):
                i += 1
                level = _level_of(parts[i])
            elif tok in ("--type", "type") and i + 1 < len(parts):
                i += 1
                new_type = parts[i]
            elif tok in ("--text", "text") and i + 1 < len(parts):
                i += 1
                new_text = " ".join(parts[i:])
            i += 1
        entries = self.chair.confirm(self.pending,
                                     confirmed=(head in ("yes", "是")),
                                     level=level, text=new_text,
                                     fact_type=new_type)
        self.pending = []
        if not entries:
            self._say("已拒绝，不写入")
            return 0
        for e in entries:
            self._say(f"已记下：{e.text}")
            if getattr(e, "confirmed", False):
                self._say("  （已确认进日记）")
        return 0

    def _diary(self, arg: str = "") -> int:
        """我确认过的记录。

        日记不是另一个库——它就是记忆层里「用户确认过」的那些条目，
        按时间排出来给人看、能改、能删。
        同一份 MD、同一个索引、同一次检索：
        AI 回答时不需要「先查日记再查记忆」。
        """
        arg = (arg or "").strip()
        items = self.chair.memory.diary(user=self.chair.user,
                                         mode=self.app.mode, limit=200)
        if not items:
            self._say("日记还是空的。")
            self._say("以后 AI 觉得某件事值得记，会先给你看一张卡片，"
                      "你点头才进来。")
            return 0
        if arg.startswith("rm "):
            try:
                n = int(arg[3:].strip())
            except ValueError:
                self._say("用法：/diary rm <序号>")
                return 1
            if n < 1 or n > len(items):
                self._say("没有这一条。")
                return 2
            it = items[n - 1]
            ok = self.chair.memory.forget_entry(it.scope, it.content_hash)
            self._say("删掉了。" if ok else "没删掉。")
            return 0 if ok else 2
        if arg.startswith("edit "):
            head, _, body = arg[5:].strip().partition(" ")
            try:
                n = int(head)
            except ValueError:
                self._say("用法：/diary edit <序号> <新说法>")
                return 1
            if n < 1 or n > len(items):
                self._say("没有这一条。")
                return 2
            body = body.strip()
            if not body:
                self._say("用法：/diary edit <序号> <新说法>")
                return 1
            it = items[n - 1]
            ok = self.chair.memory.edit_entry(it.scope, it.content_hash, body)
            self._say("改好了。" if ok else "没改成。")
            return 0 if ok else 2
        self._say("我确认过的记录（新→旧）：")
        for i, it in enumerate(items, 1):
            when = str(getattr(it, "created_at", "") or "")[:16]
            scope = "双方" if it.scope == "shared" else "自己"
            self._say(f"  {i}. [{it.fact_type}·{scope}] {it.text}")
            if when:
                self._say(f"     {when}")
        self._say("改一条：/diary edit <序号> <新说法>")
        self._say("删一条：/diary rm <序号>")
        return 0

    def _say_card(self) -> None:
        """把待确认的记忆画成卡片。

        卡片上就三格：
            **级别**（隐私 / 公开）——决定对方能不能看到这条，
                而**这件事只有用户知道**，所以由用户点头；
            **性质**（约定 / 计划 / 纪念日 / 偏好 / 事件 / 情绪）；
            **事件**（AI 润色过的一句话，用户可以改）。

        为什么级别排在最上面：
            它是三格里唯一有**不可逆后果**的一格——
            写错了就是把私事摊开给另一半。
            性质写错改一下就行，描述写错改一下就行。
        """
        for i, p in enumerate(self.pending, 1):
            self._say("")
            self._say(f"┌ 日记卡片 {i} ──────────────────────────")
            lv = getattr(p, "level", None) or LEVEL_PRIVATE
            self._say(f"│ 级别  {LEVEL_LABELS.get(lv, lv)}"
                      f"（{LEVEL_HINTS.get(lv, '')}）")
            self._say(f"│ 性质  {getattr(p, 'fact_type', '') or '事件'}")
            self._say(f"│ 事件  {p.text}")
            if getattr(p, "relay_text", ""):
                self._say(f"│ 转达  {p.relay_text}（原话留在你自己这边）")
            self._say("└──────────────────────────────────────")
        self._say("")
        self._say("  /confirm yes                 按上面的提议记下来")
        self._say("  /confirm yes private         记下来，隐私（只有你看得到）")
        self._say("  /confirm yes shared          记下来，公开（双方都知道）")
        self._say("  /confirm yes --type 约定      改性质")
        self._say("  /confirm yes --text 新说法    改事件的描述")
        self._say("  /confirm no                  不记")

    # ---------- 对话 ----------

    def _chat(self, text: str) -> int:
        # 把这一会话之前的对话带进去——不带的话 AI 看不见上一轮，
        # 「我最喜欢什么颜色？」这种追问只能靠记忆层碰运气。
        sid = self.chair.current_session()
        if not self.chair.log.exists(sid):
            # 第一次说话：把这个会话建出来并记下指针，
            # 这样下次启动会接着这个会话聊。
            sid = self.chair.new_session(sid)
        hist = self.chair.log.context(sid, mode=self.app.mode,
                                      turns=self.HISTORY_TURNS)
        # **先把用户这句话记下来**，再调模型。
        #
        # 为什么：一轮对话要好几秒，这几秒里进程可能崩（断电、Ctrl-C、
        # 被杀）。先记下来，崩了也不丢用户说的话——
        # 下次 /resume 还能看到它，AI 也接得上。
        # （以前是「拿到回复再一起记」，崩了就两头都没。）
        try:
            self.chair.log.append(sid, "user", text, mode=self.app.mode)
        except Exception:
            pass
        self._cancel.clear()
        self._busy = True
        # 动效只在没有字正在打的时候开——
        # 两个都往同一行写会糊成一团。
        if not self._tw.busy():
            self.ui.start()
        try:
            reply = self.chair.chat(text, user=self.app.user, mode=self.app.mode,
                                    history=hist or None,
                                    on_event=self._on_event,
                                    should_stop=self._cancel.is_set)
        except KeyboardInterrupt:
            # Ctrl-C：停掉这一轮，**不要**停掉整个程序。
            # 会话还在、记忆还在，用户还能接着说话。
            self._cancel.set()
            self._erase_streamed()
            self.ui.stop()
            self._say("（这一轮停了）")
            return 0
        except Exception as e:
            # 一轮对话崩了，**不该把整个终端带走**：
            # 会话还在、记忆还在，用户还能接着说话。
            # 兜底文案跟引擎用的一致（client.degraded_reply），
            # 别让用户以为是自己说错了什么。
            self._say(self.chair.client.degraded_reply())
            # 技术故障要单独报一行——
            # 用户需要知道「不是我说话有问题」，
            # 否则他只会以为 AI 不想理他。
            self._say("⚠ 这一轮出了点问题")
            self._log_error(e, text)
            return 0
        finally:
            # 无论成功还是异常，动效都要停下来并擦干净——
            # 否则终端上会留下一行半截图形。
            self.ui.stop()
            self._busy = False
            # 这一轮结束：缓冲里若还有字，提示符等它打完再回来。
            self._tw_idle()
        if getattr(reply, "cancelled", False):
            # 用户中止了：把已经显示的半截擦掉，什么都不说。
            self._erase_streamed()
            return 0
        # AI 那一半落进会话历史。
        # mode 跟着这一轮走：私密倾诉的话只在 private 的上下文里出现。
        # （用户那一半在调用模型之前就记了——见上面的注释。）
        try:
            self.chair.log.append(sid, "assistant", reply.text,
                                  mode=self.app.mode)
        except Exception:
            pass
        self._flush()
        # 技术故障要给用户一条**技术提示**。
        #
        # 为什么不让 AI 自己说：那是系统内部的状态，
        # AI 说「我连不上我的服务器」很奇怪；
        # 而用户需要知道「不是我说话有问题」。
        # 所以这句话由**宿主层**给，不经过模型。
        if getattr(reply, "error_code", ""):
            self._say(f"⚠ {reply.error_detail}")
        if reply.pending:
            self.pending = list(reply.pending)
            self._say_card()
        return 0


def main(argv: list[str] | None = None) -> int:
    import argparse
    # 输入侧同理，而且更要紧：管道/重定向里来的多半是 UTF-8
    # （脚本、其它工具、CI），按本地代码页解码会出乱码，
    # 遇到解不出来的字节还会留下落单代理字符——
    # 那些字符写 UTF-8 时会抛异常，把整轮对话打断。
    # 交互终端保留本地代码页（那是控制台真正发过来的编码）。
    try:
        if sys.stdin.isatty():
            sys.stdin.reconfigure(errors="replace")
        else:
            sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    # Windows 控制台默认 GBK，输出中文会抛 UnicodeEncodeError。
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = argparse.ArgumentParser(prog="tc", description="第三把椅子 · 终端")
    parser.add_argument("--as", dest="user", choices=["A", "B"], help="身份")
    parser.add_argument("--mode", dest="mode",
                        choices=["chat", "private", "mediation"], help="形态")
    parser.add_argument("--root", help="项目根目录（默认当前目录）")
    parser.add_argument("--mock", action="store_true", help="使用 mock 模型")
    parser.add_argument("--no-ui", action="store_true",
                        help="关掉终端像素动效")
    parser.add_argument("--command", help="执行单条命令后退出")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve() if args.root else Path.cwd()
    app = App(load_config(root), use_mock=args.mock)
    if args.user:
        app.switch_user(args.user)
    if args.mode:
        app.switch_mode(args.mode)
    if args.no_ui:
        app.cfg.ui.enabled = False
    repl = Repl(app)

    if args.command:
        code = repl.dispatch(args.command)
        app.close()
        return code
    try:
        return repl.run()
    finally:
        app.close()


if __name__ == "__main__":
    sys.exit(main())
