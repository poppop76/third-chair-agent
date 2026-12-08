// -*- coding: utf-8 -*-
// 端到端：真的起服务、真的起 Python worker、真的打契约。
//
// 这条测试是整个基座的「合闸」——
// 前面所有单元测试都可能在某处想当然，
// 只有真跑一遍才知道这七个端点是不是真的通了。
//
// 用 mock 端点：不花模型钱，但走的是同一条链路
// （编排 -> 提取 -> 审稿 -> 门禁 -> 落盘）。
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { join } from "node:path";
import { startServer, type ServerHandle } from "../src/server.ts";

const REPO_ROOT = fileURLToPath(new URL("../..", import.meta.url));

// **测试根目录必须是隔离的。**
//
// 原来这里指仓库根，于是测试把记忆写进了 memories/private/、
// 提示写进了 memories/hints/ 和 hint_channel/、
// 转达账本写进了 state/carries.json ——
// memories/ 是**真实数据**（README 明说），测试不能碰。
//
// 隔离怎么做，见 helpers/isolated-root.ts。
import { makeIsolatedRoot, type IsolatedRoot } from "./helpers/isolated-root.ts";

const isolated: IsolatedRoot = makeIsolatedRoot("e2e_root");
const TEST_ROOT = isolated.root;

process.env["TC_ROOT"] = TEST_ROOT;
// 数据根是临时目录，但**代码**还在仓库里 ——
// 这两个必须分开指定，否则 worker import 不到 tc 包。
process.env["TC_PYTHONPATH"] = join(REPO_ROOT, "src");
process.env["TC_MOCK"] = "1";
process.env["TC_PYTHON"] = process.env["TC_PYTHON"] ?? "python";
process.env["TC_API_TOKEN"] = "test-token";
process.env["TC_LOG_LEVEL"] = "silent";
process.env["TC_REQUEST_TIMEOUT_MS"] = "60000";

let handle: ServerHandle;

before(async () => {
  handle = await startServer();
});

after(async () => {
  await handle.close();
  // 测试数据不留着——下一次跑是干净的。
  isolated.dispose();
});

interface Res {
  status: number;
  body: Record<string, unknown>;
}

async function req(
  method: string,
  path: string,
  body?: unknown,
  token = "test-token",
): Promise<Res> {
  const headers: Record<string, string> = {
    "content-type": "application/json",
  };
  if (token !== "") headers["authorization"] = `Bearer ${token}`;
  const res = await fetch(`${handle.url}${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await res.text();
  let parsed: Record<string, unknown> = {};
  try {
    parsed = JSON.parse(text) as Record<string, unknown>;
  } catch {
    parsed = { raw: text };
  }
  return { status: res.status, body: parsed };
}

test("health：版本握手", async () => {
  const r = await req("GET", "/v1/health");
  assert.equal(r.status, 200);
  assert.equal(r.body["ok"], true);
  assert.equal(r.body["contract_version"], "v1");
});

test("没有令牌 -> 401", async () => {
  const r = await req("GET", "/v1/health", undefined, "");
  assert.equal(r.status, 401);
  assert.equal(r.body["error_code"], "privacy");
});

test("令牌不对 -> 401", async () => {
  const r = await req("GET", "/v1/health", undefined, "wrong");
  assert.equal(r.status, 401);
});

test("chat：一次陪伴对话", async () => {
  const r = await req("POST", "/v1/chat", {
    message: "今天做了红烧肉",
    user: "u_62cd73a5e5",
    mode: "chat",
  });
  assert.equal(r.status, 200, JSON.stringify(r.body));
  assert.equal(typeof r.body["text"], "string");
  assert.ok(Array.isArray(r.body["pending"]));
  assert.ok(typeof r.body["trace_id"] === "string");
});

test("chat：成员标识格式不对 -> 400", async () => {
  const r = await req("POST", "/v1/chat", {
    message: "你好",
    user: "A",
  });
  assert.equal(r.status, 400);
  assert.equal(r.body["error_code"], "protocol");
});

test("chat：不带 user 也行（用引擎当前的成员标识）", async () => {
  const r = await req("POST", "/v1/chat", { message: "不带 user" });
  assert.equal(r.status, 200, JSON.stringify(r.body));
  assert.equal(typeof r.body["text"], "string");
});

test("health：报出本机成员标识", async () => {
  const r = await req("GET", "/v1/health");
  assert.equal(r.status, 200);
  const mid = r.body["member_id"];
  assert.equal(typeof mid, "string");
  assert.match(String(mid), /^u_[0-9a-f]{10}$/);
});

test("chat：缺 message -> 400", async () => {
  const r = await req("POST", "/v1/chat", { user: "u_dev" });
  assert.equal(r.status, 400);
});

test("chat/stream：NDJSON，末行是 final", async () => {
  const res = await fetch(`${handle.url}/v1/chat/stream`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      authorization: "Bearer test-token",
    },
    body: JSON.stringify({
      message: "流式测试",
      user: "u_62cd73a5e5",
      mode: "chat",
    }),
  });
  assert.equal(res.status, 200);
  assert.match(res.headers.get("content-type") ?? "", /x-ndjson/);
  const text = await res.text();
  const lines = text.split("\n").filter((l) => l.trim());
  assert.ok(lines.length > 0, "应该至少有一行");
  const events = lines.map((l) => JSON.parse(l) as Record<string, unknown>);
  const last = events[events.length - 1]!;
  assert.equal(last["event"], "final", "末行必须是 final");
  const names = events.map((e) => e["event"]);
  assert.ok(
    names.some((n) => n === "phase" || n === "tool" || n === "delta"),
    `应该有中间事件，实际: ${JSON.stringify(names)}`,
  );
});

test("数据端点：记忆页 / 我的页 / 地图页 / 匹配页都能拿到东西", async () => {
  // 记忆页：检索
  const s = await req("POST", "/v1/memory/search", {
    query: "红烧肉",
    layers: ["L1"],
    user: "u_62cd73a5e5",
    mode: "chat",
  });
  assert.equal(s.status, 200, JSON.stringify(s.body));
  assert.ok(Array.isArray(s.body["items"]));

  // 记忆页：印象（= 用户性格那一块）
  const im = await req("GET", "/v1/memory/impressions?user=u_62cd73a5e5");
  assert.equal(im.status, 200, JSON.stringify(im.body));
  assert.ok(Array.isArray(im.body["items"]));

  // 记忆页：话题段
  const ep = await req("GET", "/v1/memory/episodes?user=u_62cd73a5e5");
  assert.equal(ep.status, 200, JSON.stringify(ep.body));
  assert.ok(Array.isArray(ep.body["items"]));

  // 我的页：性格
  const pe = await req("GET", "/v1/persona");
  assert.equal(pe.status, 200, JSON.stringify(pe.body));
  assert.equal(typeof pe.body["key"], "string");
  assert.equal(typeof pe.body["tone"], "string");
  // 安全边界不给看
  assert.equal(pe.body["guard"], undefined);

  // 我的页：切性格
  const sw = await req("PUT", "/v1/persona", { key: "gentle" });
  assert.equal(sw.status, 200, JSON.stringify(sw.body));
  assert.equal(sw.body["key"], "gentle");

  // 我的页：用量
  const u = await req("GET", "/v1/usage");
  assert.equal(u.status, 200, JSON.stringify(u.body));
  assert.equal(typeof u.body["calls"], "number");

  // 我的页：进度
  const pr = await req("GET", "/v1/progress");
  assert.equal(pr.status, 200, JSON.stringify(pr.body));

  // 地图页：观察视图
  const ob = await req("GET", "/v1/observation?user=u_62cd73a5e5");
  assert.equal(ob.status, 200, JSON.stringify(ob.body));
  assert.ok("mine" in ob.body, "应该有 mine");
  assert.ok("shared_with_me" in ob.body, "应该有 shared_with_me");

  // 地图页：共享开关（默认关）
  const ds = await req("GET", "/v1/device-share?user=u_62cd73a5e5");
  assert.equal(ds.status, 200, JSON.stringify(ds.body));
  assert.equal(ds.body["enabled"], false, "大开关默认必须关");
  assert.ok(Array.isArray(ds.body["fields"]));

  // 匹配页：关系状态
  const rel = await req("GET", "/v1/relation");
  assert.equal(rel.status, 200, JSON.stringify(rel.body));
  assert.equal(typeof rel.body["member_id"], "string");
  assert.equal(rel.body["bound"], false);

  // 匹配页：生成邀请码
  const inv = await req("POST", "/v1/relation/invite", {});
  assert.equal(inv.status, 200, JSON.stringify(inv.body));
  assert.equal(typeof inv.body["code"], "string");
  assert.match(String(inv.body["uri"]), /^thirdchair:\/\/join\?code=/);
});

test("批 A：约会模式 / 提示词编辑 / 解绑", async () => {
  // 约会模式：先看当前状态（没有就是空对象）
  const dm0 = await req("GET", "/v1/date-mode");
  assert.equal(dm0.status, 200, JSON.stringify(dm0.body));
  assert.equal(dm0.body["active"], false, "一开始没有进行中的约会模式");

  // 开启（带权限快照——不记快照就还原不了）
  const dm = await req("POST", "/v1/date-mode", {
    minutes: 60,
    baseline: { location: "while_in_use", motion: false },
  });
  assert.equal(dm.status, 200, JSON.stringify(dm.body));
  assert.equal(dm.body["active"], true);
  const session = dm.body["session"] as Record<string, unknown>;
  assert.equal(session["state"], "active");
  assert.equal(session["permissions"], "elevated");

  // 结束 —— 结束不等于还原
  const dmEnd = await req("POST", "/v1/date-mode/end", {});
  assert.equal(dmEnd.status, 200, JSON.stringify(dmEnd.body));
  const pending = await req("GET", "/v1/date-mode/restore-pending");
  assert.equal(pending.status, 200, JSON.stringify(pending.body));
  assert.ok(Array.isArray(pending.body["items"]));
  assert.ok(pending.body["items"].length > 0, "权限还没还原，应该列出来");

  // 系统回报已还原
  const sid = (pending.body["items"][0] as Record<string, unknown>)["id"];
  const done = await req("POST", "/v1/date-mode/restored", { session_id: sid });
  assert.equal(done.status, 200, JSON.stringify(done.body));
  const after = await req("GET", "/v1/date-mode/restore-pending");
  assert.equal((after.body["items"] as unknown[]).length, 0);

  // 提示词编辑：改 tone
  const set = await req("PUT", "/v1/persona/prompt", { tone: "说话轻一点，别急着给建议。" });
  assert.equal(set.status, 200, JSON.stringify(set.body));
  assert.equal(set.body["tone"], "说话轻一点，别急着给建议。");

  // 改完再读，认得出来
  const got = await req("GET", "/v1/persona");
  assert.equal(got.body["tone"], "说话轻一点，别急着给建议。");

  // 解绑
  const ub = await req("POST", "/v1/relation/unbind", {});
  assert.equal(ub.status, 200, JSON.stringify(ub.body));
  assert.equal(ub.body["ok"], true);
});

test("调用链：chat 返回 trace_id，能查到全过程", async () => {
  const chat = await req("POST", "/v1/chat", {
    message: "今天做了红烧肉",
    user: "u_62cd73a5e5",
    mode: "chat",
  });
  assert.equal(chat.status, 200, JSON.stringify(chat.body));
  const traceId = chat.body["trace_id"];
  assert.equal(typeof traceId, "string");
  assert.ok(traceId.length > 0, "应该有 trace_id");

  const tr = await req("GET", `/v1/trace/${traceId}`);
  assert.equal(tr.status, 200, JSON.stringify(tr.body));
  assert.equal(tr.body["trace_id"], traceId);
  const rounds = tr.body["rounds"] as Record<string, unknown>[];
  assert.ok(Array.isArray(rounds));
  assert.ok(rounds.length > 0, "应该记到至少一次模型调用");
  // 每一轮都要有用量
  for (const r of rounds) {
    const u = r["usage"] as Record<string, unknown>;
    assert.ok(u, "每轮都要有用量");
    assert.equal(typeof u["prompt_tokens"], "number");
    assert.equal(typeof u["completion_tokens"], "number");
  }
  // 合计要对得上
  const totals = tr.body["totals"] as Record<string, unknown>;
  assert.equal(totals["calls"], rounds.length);
  assert.equal(typeof totals["cost_usd"], "number");
  // 没配价格时要标 priced=false，宿主才能显示「未配置价格」
  assert.equal(typeof totals["priced"], "boolean");
});

test("调用链：查不到的 id 返回空轮次（不是错误）", async () => {
  const r = await req("GET", "/v1/trace/t_nosuchtrace");
  assert.equal(r.status, 200, JSON.stringify(r.body));
  assert.deepEqual(r.body["rounds"], []);
});

test("confirm：缺 action -> 400（契约要求 id + action）", async () => {
  const r = await req("POST", "/v1/confirm", { confirmed: true });
  assert.equal(r.status, 400);
  assert.equal(r.body["error_code"], "protocol");
});

test("confirm：未知卡片 -> empty", async () => {
  const r = await req("POST", "/v1/confirm", {
    id: "nosuchcard",
    action: "confirm",
  });
  assert.ok(r.status >= 400, `应该报错，实际 ${r.status}`);
  assert.equal(r.body["error_code"], "empty");
});

test("chat：返回通用卡片（cards）", async () => {
  const r = await req("POST", "/v1/chat", {
    message: "今天做了红烧肉",
    user: "u_62cd73a5e5",
    mode: "chat",
  });
  assert.equal(r.status, 200, JSON.stringify(r.body));
  const cards = r.body["cards"];
  assert.ok(Array.isArray(cards), "cards 必须是数组");
  assert.ok(cards.length > 0, "这一轮应该产出至少一张卡片");
  const c = cards[0] as Record<string, unknown>;
  assert.equal(c["type"], "memory");
  assert.equal(typeof c["id"], "string");
  assert.ok(Array.isArray(c["fields"]));
  assert.ok(Array.isArray(c["actions"]));
  // 字段必须是「给用户看的名字」，不是内部名
  const fields = c["fields"] as Record<string, unknown>[];
  assert.ok(fields.some((f) => f["label"] === "描述"));
  // 动作要标出哪个会真的执行
  const actions = c["actions"] as Record<string, unknown>[];
  assert.ok(actions.some((a) => a["executes"] === true));
});

test("confirm：回执一张卡片 -> 落盘", async () => {
  // 先聊一句，拿到卡片
  const chat = await req("POST", "/v1/chat", {
    message: "今天做了红烧肉，还挺香的",
    user: "u_62cd73a5e5",
    mode: "chat",
  });
  assert.equal(chat.status, 200, JSON.stringify(chat.body));
  const cards = chat.body["cards"] as Record<string, unknown>[];
  const card = cards.find((c) => c["type"] === "memory");
  assert.ok(card, "应该有一张记忆卡");

  // 回执它
  const r = await req("POST", "/v1/confirm", {
    id: card!["id"],
    action: "confirm",
    values: { text: "今天做了红烧肉（用户改过）" },
  });
  assert.equal(r.status, 200, JSON.stringify(r.body));
  assert.equal(r.body["executed"], true);
  assert.ok(Array.isArray(r.body["written"]));
});

test("cards：待确认的卡能重新拿到（应用被杀也要在）", async () => {
  const chat = await req("POST", "/v1/chat", {
    message: "今天做了红烤肉",
    user: "u_62cd73a5e5",
    mode: "chat",
  });
  assert.equal(chat.status, 200, JSON.stringify(chat.body));
  const cards = chat.body["cards"] as Record<string, unknown>[];
  const card = cards.find((c) => c["type"] === "memory");
  assert.ok(card, "应该有一张记忆卡");

  // 拉一次待确认的卡：应用被杀掉之后要能拿得到
  const list = await req("GET", "/v1/cards");
  assert.equal(list.status, 200, JSON.stringify(list.body));
  const ids = (list.body["cards"] as Record<string, unknown>[]).map(
    (c) => c["id"],
  );
  assert.ok(ids.includes(card!["id"]), "待确认的卡要能拿到");
  assert.equal(list.body["count"], ids.length);

  // 回执过的卡就不应该还在
  const r = await req("POST", "/v1/confirm", {
    id: card!["id"],
    action: "decline",
  });
  assert.equal(r.status, 200, JSON.stringify(r.body));
  const list2 = await req("GET", "/v1/cards");
  const ids2 = (list2.body["cards"] as Record<string, unknown>[]).map(
    (c) => c["id"],
  );
  assert.ok(!ids2.includes(card!["id"]), "回执过的卡不该还在");
});

test("提醒卡：确认后写本地账本 + 投递对方提示池", async () => {
  // mock 只在消息里出现「陪 / 提醒」这类信号时给一句提醒
  const chat = await req("POST", "/v1/chat", {
    message: "最近有点想让他多陪陪我",
    user: "u_62cd73a5e5",
    mode: "chat",
  });
  assert.equal(chat.status, 200, JSON.stringify(chat.body));
  const cards = (chat.body["cards"] ?? []) as Record<string, unknown>[];
  const hint = cards.find((c) => c["type"] === "hint");
  assert.ok(hint, `应该有一张提醒卡，实际: ${JSON.stringify(cards)}`);

  // 卡片上应该写明「原话留在你这边」——这是这个功能的核心承诺
  const note = String(hint!["note"] ?? "");
  assert.match(note, /原话/);

  // 用卡片自带的改写版回执（用户也可以改，改完仍然是改写版）
  const r = await req("POST", "/v1/confirm", {
    id: hint!["id"],
    action: "confirm",
  });
  assert.equal(r.status, 200, JSON.stringify(r.body));
  assert.equal(r.body["executed"], true);
  // 投递到对方提示池
  assert.equal(r.body["delivered"], true, "应该投递到对方提示池");
  // 自己也留了账（我传达了哪些提醒）
  assert.ok(r.body["carry_id"], "应该写进自己的转达账本");
});

test("提醒卡：照抄原话会被泄露率守卫拒掉", async () => {
  const chat = await req("POST", "/v1/chat", {
    message: "最近有点想让他多陪陪我",
    user: "u_62cd73a5e5",
    mode: "chat",
  });
  const cards = (chat.body["cards"] ?? []) as Record<string, unknown>[];
  const hint = cards.find((c) => c["type"] === "hint");
  assert.ok(hint, "应该有一张提醒卡");

  // 把文本改成原话本身 -> 必须被拒
  // （这是产品承诺：递出去的那句不能是原话的复制）
  const r = await req("POST", "/v1/confirm", {
    id: hint!["id"],
    action: "confirm",
    values: { text: "最近有点想让他多陪陪我" },
  });
  assert.equal(r.status, 200, JSON.stringify(r.body));
  assert.equal(r.body["executed"], false);
  assert.match(String(r.body["reason"] ?? ""), /太像原话|重合/);
});

test("confirm：decline 不执行", async () => {
  const chat = await req("POST", "/v1/chat", {
    message: "今天天气不错",
    user: "u_62cd73a5e5",
    mode: "chat",
  });
  const cards = (chat.body["cards"] ?? []) as Record<string, unknown>[];
  if (cards.length === 0) return; // 这一轮没卡片就不测了
  const r = await req("POST", "/v1/confirm", {
    id: cards[0]!["id"],
    action: "decline",
  });
  assert.equal(r.status, 200, JSON.stringify(r.body));
  assert.equal(r.body["executed"], false);
});

test("memory.list：当前可见的记忆", async () => {
  const r = await req("GET", "/v1/memory/list?user=u_62cd73a5e5&mode=chat");
  assert.equal(r.status, 200, JSON.stringify(r.body));
  assert.ok(Array.isArray(r.body["items"]));
});

test("memory.diary：我确认过的记录", async () => {
  const r = await req("GET", "/v1/memory/diary?user=u_62cd73a5e5&mode=chat");
  assert.equal(r.status, 200, JSON.stringify(r.body));
  assert.ok(Array.isArray(r.body["items"]));
});

test("translate：缺一边的话 -> 400", async () => {
  const r = await req("POST", "/v1/translate", { a_said: "你每次都说下次" });
  assert.equal(r.status, 400);
  assert.equal(r.body["error_code"], "protocol");
});

test("translate：两边都在 -> 走通", async () => {
  const r = await req("POST", "/v1/translate", {
    a_said: "你每次都说下次，结果呢。",
    b_said: "我最近真的很忙，不是不想回你。",
    user: "u_62cd73a5e5",
  });
  assert.equal(r.status, 200, JSON.stringify(r.body));
  assert.equal(typeof r.body["text_for_a"], "string");
  assert.equal(typeof r.body["text_for_b"], "string");
});

test("数据迁移：导出得到密文包，明文不在里面", async () => {
  const r = await req("POST", "/v1/backup/export", {
    passphrase: "迁移口令一二三",
    sections: ["memories"],
  });
  assert.equal(r.status, 200, JSON.stringify(r.body));
  const pkg = r.body["package"] as Record<string, unknown>;
  assert.ok(pkg, "没有 package");
  assert.equal(pkg["format"], "third-chair-migration/v1");
  assert.ok(typeof pkg["salt"] === "string" && pkg["salt"].length > 0);
  assert.ok(typeof pkg["nonce"] === "string" && pkg["nonce"].length > 0);
  assert.ok(typeof pkg["ciphertext"] === "string");
  // 明文不该出现在密文里
  assert.ok(!String(pkg["ciphertext"]).includes("迁移口令"));
});

test("数据迁移：导回去", async () => {
  const exp = await req("POST", "/v1/backup/export", {
    passphrase: "迁移口令一二三",
    sections: ["memories"],
  });
  assert.equal(exp.status, 200);
  const pkg = exp.body["package"];

  const imp = await req("POST", "/v1/backup/import", {
    package: pkg,
    passphrase: "迁移口令一二三",
  });
  assert.equal(imp.status, 200, JSON.stringify(imp.body));
  assert.equal(imp.body["ok"], true);
  const restored = imp.body["restored"] as Record<string, unknown>;
  assert.ok(restored, "没有 restored");
});

test("数据迁移：口令错 -> 400，而且什么都没写", async () => {
  const exp = await req("POST", "/v1/backup/export", {
    passphrase: "迁移口令一二三",
    sections: ["memories"],
  });
  const pkg = exp.body["package"];
  const bad = await req("POST", "/v1/backup/import", {
    package: pkg,
    passphrase: "错的口令",
  });
  assert.equal(bad.status, 400);
  assert.equal(bad.body["error_code"], "protocol");
});

test("数据迁移：缺口令 -> 400", async () => {
  const r = await req("POST", "/v1/backup/export", { sections: ["memories"] });
  assert.equal(r.status, 400);
});

// ---------- 地图供应商 ----------

test("地图供应商：默认没选", async () => {
  const r = await req("GET", "/v1/map-provider");
  assert.equal(r.status, 200, JSON.stringify(r.body));
  assert.equal(r.body["selected"], "");
  assert.deepEqual(r.body["available"], []);
});

test("地图供应商：宿主报可用列表 + 用户选一家", async () => {
  let r = await req("PUT", "/v1/map-provider", {
    available: ["amap", "baidu"],
  });
  assert.equal(r.status, 200, JSON.stringify(r.body));
  assert.deepEqual(r.body["available"], ["amap", "baidu"]);
  assert.equal(r.body["selected"], "", "只报可用列表不该改选择");

  r = await req("PUT", "/v1/map-provider", { selected: "baidu" });
  assert.equal(r.status, 200, JSON.stringify(r.body));
  assert.equal(r.body["selected"], "baidu");
  // 百度原生是 BD-09，要转成 GCJ-02 才能跟别人对齐。
  assert.equal(r.body["native_coordinate_system"], "bd09");
  assert.equal(r.body["route_provider"], "baidu", "选了哪家，路径规划默认跟哪家");
});

test("地图供应商：不认识的厂商 -> 400", async () => {
  const r = await req("PUT", "/v1/map-provider", { selected: "google" });
  assert.equal(r.status, 400);
});

// ---------- 供应商（模型 / 地图） ----------

test("供应商：默认清单里有厂商，而且永远不含 Key", async () => {
  const r = await req("GET", "/v1/providers");
  assert.equal(r.status, 200, JSON.stringify(r.body));
  const model = r.body["model"] as Record<string, unknown>;
  const providers = model["providers"] as Array<Record<string, unknown>>;
  assert.ok(providers.length >= 10, "内置的模型厂商至少得十来家");
  const ids = providers.map((p) => String(p["id"]));
  assert.ok(ids.includes("deepseek"));
  assert.ok(ids.includes("openai"));
  assert.ok(ids.includes("custom"), "中转站要能用「自定义」那一档");
  // **清单里绝不能出现 Key 本身**——只有 has_key 这种布尔。
  for (const p of providers) {
    assert.equal(p["api_key"], undefined);
    assert.equal(typeof p["has_key"], "boolean");
  }
  const maps = (r.body["map"] as Record<string, unknown>)["providers"] as Array<
    Record<string, unknown>
  >;
  assert.equal(maps.length, 3, "高德 / 百度 / 腾讯");
});

test("供应商：存模型清单 -> 开关和顺序都存得住", async () => {
  const r = await req("PUT", "/v1/providers", {
    kind: "model",
    providers: [
      { id: "deepseek", enabled: true, order: 0, base_url: "https://api.deepseek.com/v1" },
      { id: "openai", enabled: false, order: 1, base_url: "https://api.openai.com/v1" },
    ],
    active: "deepseek",
  });
  assert.equal(r.status, 200, JSON.stringify(r.body));
  const model = r.body["model"] as Record<string, unknown>;
  assert.equal(model["active"], "deepseek");
  const providers = model["providers"] as Array<Record<string, unknown>>;
  const openai = providers.find((p) => p["id"] === "openai");
  assert.equal(openai["enabled"], false);
});

test("供应商：地址不合法 -> 400", async () => {
  const r = await req("PUT", "/v1/providers", {
    kind: "model",
    providers: [{ id: "custom", base_url: "ftp://不是-http" }],
  });
  assert.equal(r.status, 400);
});

test("供应商：Key 存进去拿不到明文，但 has_key 变 true", async () => {
  let r = await req("POST", "/v1/providers/keys", {
    kind: "model",
    id: "deepseek",
    value: "sk-test-1234567890",
  });
  assert.equal(r.status, 200, JSON.stringify(r.body));

  r = await req("GET", "/v1/providers");
  const providers = (r.body["model"] as Record<string, unknown>)["providers"] as
    Array<Record<string, unknown>>;
  const ds = providers.find((p) => p["id"] === "deepseek");
  assert.equal(ds["has_key"], true);
  assert.equal(JSON.stringify(r.body).includes("sk-test-1234567890"), false,
    "响应里不能出现 Key 明文");

  // 删掉，后面的测试干净。
  r = await req("DELETE", "/v1/providers/keys", { kind: "model", id: "deepseek" });
  assert.equal(r.status, 200, JSON.stringify(r.body));
});

test("供应商：没配 Key 就激活 -> 400（说清楚缺什么）", async () => {
  const r = await req("POST", "/v1/providers/activate", {
    kind: "model",
    id: "deepseek",
  });
  assert.equal(r.status, 400);
  assert.match(String(r.body["error_detail"]), /Key/);
});

test("供应商：地图 key 存进保管库", async () => {
  let r = await req("POST", "/v1/providers/keys", {
    kind: "map",
    id: "amap",
    slot: "web",
    value: "fake-amap-web-key",
  });
  assert.equal(r.status, 200, JSON.stringify(r.body));

  r = await req("GET", "/v1/providers");
  const maps = (r.body["map"] as Record<string, unknown>)["providers"] as Array<
    Record<string, unknown>
  >;
  const amap = maps.find((p) => p["id"] === "amap");
  const slots = amap["slots"] as Array<Record<string, unknown>>;
  const web = slots.find((s) => s["slot"] === "web");
  assert.equal(web["has_key"], true);
  assert.equal(JSON.stringify(r.body).includes("fake-amap-web-key"), false);
});

// ---------- 提示词（形象 / 性格） ----------

test("提示词：系统原来的设定原样端出来（形象可改、行为规范只读）", async () => {
  const r = await req("GET", "/v1/prompts");
  assert.equal(r.status, 200, JSON.stringify(r.body));
  const v = r.body as {
    image: string;
    image_default: string;
    image_edited: boolean;
    rules: string;
    rules_editable: boolean;
    persona_tone: string;
  };
  // **形象**：系统的原文得真的给出来（用户要在这上面改）。
  assert.ok(v.image.length > 100, "形象原文太短了");
  assert.ok(v.image.includes("你是谁"), "形象原文里应该有「你是谁」那段");
  assert.equal(v.image, v.image_default, "没改过的时候，现行 == 原文");
  assert.equal(v.image_edited, false);
  // **行为规范**：给看，但明确标成不可改。
  assert.ok(v.rules.length > 100, "行为规范太短了");
  assert.equal(v.rules_editable, false, "行为规范不该能改");
});

test("提示词：改形象 -> 存下来 -> 读回来还是改过的那份", async () => {
  let r = await req("PUT", "/v1/prompts", { image: "【你是谁】\n\n你是测试用的形象。" });
  assert.equal(r.status, 200, JSON.stringify(r.body));
  assert.equal(r.body["image_edited"], true);
  assert.ok(String(r.body["image"]).includes("测试用的形象"));

  r = await req("GET", "/v1/prompts");
  assert.ok(String(r.body["image"]).includes("测试用的形象"), "读回来的不是改过的那份");
  // 原文还在（能对照、能恢复）。
  assert.ok(String(r.body["image_default"]).includes("你是谁"));

  // 恢复
  r = await req("PUT", "/v1/prompts", { image: "" });
  assert.equal(r.body["image_edited"], false);
  assert.equal(r.body["image"], r.body["image_default"]);
});

test("提示词：改形象当场生效（下一轮就用它）", async () => {
  await req("PUT", "/v1/prompts", { image: "【你是谁】\n\n你现在是一只鹦鹉。" });
  const r = await req("POST", "/v1/chat", { message: "你是谁？" });
  assert.equal(r.status, 200, JSON.stringify(r.body));
  // mock 端点不会真的调模型，所以这里只能验「没报错、拿到了回复」。
  assert.ok(typeof r.body["text"] === "string");
  await req("PUT", "/v1/prompts", { image: "" });
});

// ---------- 性格 / 画像 ----------

test("性格清单：每档都带原始设定（界面上要能看见系统原来怎么写的）", async () => {
  const r = await req("GET", "/v1/persona/list");
  assert.equal(r.status, 200, JSON.stringify(r.body));
  const list = r.body["personas"] as Array<Record<string, unknown>>;
  assert.ok(list.length >= 4, "至少得四档性格");
  const keys = list.map((p) => String(p["key"]));
  assert.ok(keys.includes("default"));
  assert.ok(keys.includes("gentle"));
  // **原始措辞要给出来**——用户得先看见它原来是怎么写的。
  const gentle = list.find((p) => p["key"] === "gentle");
  assert.ok(String(gentle?.["tone"] ?? "").length > 10, "gentle 得有原始措辞");
  assert.equal(typeof gentle?.["max_sentences"], "number");
  assert.equal(typeof gentle?.["ask_followup"], "boolean");
});

test("提示词：措辞和「我的性格」分开存，画像能读回来", async () => {
  let r = await req("PUT", "/v1/persona/prompt", {
    tone: "说话再直接一点，别绕。",
    profile: "习惯先说感受再说事。",
  });
  assert.equal(r.status, 200, JSON.stringify(r.body));
  assert.equal(r.body["tone"], "说话再直接一点，别绕。");
  assert.equal(r.body["profile"], "习惯先说感受再说事。");

  r = await req("GET", "/v1/persona");
  assert.equal(r.status, 200);
  assert.equal(r.body["tone"], "说话再直接一点，别绕。");
  assert.equal(r.body["profile"], "习惯先说感受再说事。");
  // **预设原本的措辞也要给**（用户改的是它的副本）。
  assert.equal(typeof r.body["default_tone"], "string");
});

test("提示词：画像留空就是没归纳过", async () => {
  const r = await req("PUT", "/v1/persona/prompt", { tone: "", profile: "" });
  assert.equal(r.status, 200, JSON.stringify(r.body));
  assert.equal(r.body["profile"], "");
});

// ---------- 原始轨迹 ----------

test("原始轨迹：上报过的点能读回来，界面才画得出「今天走过的路」", async () => {
  // 一段「静止 -> 移动 -> 静止」的点。
  const base = Date.now() - 3600_000;
  const pts = [];
  for (let i = 0; i < 12; i++) {
    pts.push({
      ts: new Date(base + i * 60_000).toISOString(),
      lon: 116.397 + i * 0.0008,
      lat: 39.909 + i * 0.0004,
      accuracy_m: 12,
      speed_mps: i > 2 && i < 9 ? 8 : 0,
      provider: "system",
      anchor: "",
    });
  }
  let r = await req("POST", "/v1/observation/points", { points: pts, flush: true });
  assert.equal(r.status, 200, JSON.stringify(r.body));

  r = await req("GET", "/v1/observation/track");
  assert.equal(r.status, 200, JSON.stringify(r.body));
  const track = r.body as {
    date: string;
    points: Array<{ lng: number; lat: number }>;
    stays: unknown[];
    trips: unknown[];
  };
  assert.ok(Array.isArray(track.points));
  assert.ok(track.points.length > 0, "读得到点");
  assert.ok(Array.isArray(track.stays));
  assert.ok(Array.isArray(track.trips));
  // 坐标要在场（界面直接拿来钉图钉）。
  assert.equal(typeof track.points[0]?.lng, "number");
  assert.equal(typeof track.points[0]?.lat, "number");
});

// ---------- 原始定位点 ----------

/**
 * 造一段「静止 -> 开车 -> 静止」的定位点。
 *
 * 时间用**过去**的：采集器会拿「现在」跟最后一个点比，
 * 差太久就认为采集断了、把还开着的段落结算掉——
 * 这样一段数据能一次落全，方便断言。
 */
const POINT_BASE = Date.now() - 60 * 60 * 1000;

function makePoints(): unknown[] {
  const base = POINT_BASE;
  const lon0 = 116.397;
  const lat0 = 39.908;
  const mPerDegLon = 111320 * Math.cos((lat0 * Math.PI) / 180);
  const mPerDegLat = 111320;
  const out: unknown[] = [];
  const push = (i: number, dist: number, speed: number) => {
    out.push({
      ts: new Date(base + i * 20_000).toISOString(),
      lon: lon0 + dist / mPerDegLon,
      lat: lat0,
      accuracy_m: 10,
      speed_mps: speed,
      coord_system: "gcj02",
      provider: "amap",
    });
  };
  // 前 10 分钟：站着不动（只有一点抖动）
  for (let i = 0; i < 30; i++) push(i, i * 0.2, 0);
  // 中间 15 分钟：以 20 m/s 开出去
  for (let i = 0; i < 45; i++) push(30 + i, 6 + (i * 20 * 20), 20);
  // 后 10 分钟：又停住了
  for (let i = 0; i < 30; i++) push(75 + i, 18006 + i * 0.2, 0);
  return out;
}

test("原始定位点：上报一批，算出停留和行程", async () => {
  const r = await req("POST", "/v1/observation/points", { points: makePoints() });
  assert.equal(r.status, 200, JSON.stringify(r.body));
  assert.equal(r.body["accepted"], 105);
  assert.equal(r.body["rejected"], 0);
  assert.ok(Array.isArray(r.body["stays"]));
  assert.ok(Array.isArray(r.body["trips"]));
  assert.ok((r.body["trips"] as unknown[]).length >= 1, "应该切出一段行程");
  assert.ok((r.body["stays"] as unknown[]).length >= 1, "应该切出停留");
});

test("原始定位点：同一批再报一次 -> 不多出段落（幂等）", async () => {
  const r = await req("POST", "/v1/observation/points", { points: makePoints() });
  assert.equal(r.status, 200, JSON.stringify(r.body));
  assert.equal((r.body["trips"] as unknown[]).length, 0);
  assert.equal((r.body["stays"] as unknown[]).length, 0);
});

test("原始定位点：缺时间戳 -> 400", async () => {
  const r = await req("POST", "/v1/observation/points", {
    points: [{ lon: 116.4, lat: 39.9 }],
  });
  assert.equal(r.status, 400);
});

test("原始定位点：points 不是数组 -> 400", async () => {
  const r = await req("POST", "/v1/observation/points", { points: "nope" });
  assert.equal(r.status, 400);
});

test("路径规划：回填把估算距离换成真实路网距离", async () => {
  const trips = await req("GET", "/v1/observation");
  assert.equal(trips.status, 200);
  const mine = trips.body["mine"] as { days?: { map?: { segments?: unknown[] } }[] };
  const segs = (mine.days ?? [])
    .flatMap((d) => d.map?.segments ?? [])
    .filter((s) => s && typeof s === "object") as Record<string, unknown>[];
  if (segs.length === 0) return;         // 这台机器没数据可回填，跳过
  const seg = segs[0];
  const r = await req("POST", "/v1/observation/routes", {
    segments: [
      {
        start: seg["start"],
        end: seg["end"],
        distance_km: 33.3,
        duration_min: 17,
        source: "route",
      },
    ],
  });
  assert.equal(r.status, 200, JSON.stringify(r.body));
  assert.equal(r.body["updated"], 1, JSON.stringify(r.body));
});

test("未知端点 -> 404", async () => {
  const r = await req("GET", "/v1/nope");
  assert.equal(r.status, 404);
});
