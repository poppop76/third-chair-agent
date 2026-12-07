# 第三把椅子 · 服务端数据模型

> 这份文档回答一个问题：**服务器上存什么、不存什么、为什么这么分。**
> 可执行的 DDL 在 [`schema.mysql.sql`](schema.mysql.sql)（MySQL 8.0）。
> 约束行为由 [`backend/tools/verify-schema.mjs`](../backend/tools/verify-schema.mjs) 实测守着（64 项）。

---

> 上游：[`backend-architecture.md`](backend-architecture.md)（先定架构，再定这张表）。
> 本文回答「服务器上存什么、不存什么、为什么这么分」。

## 一、先划边界（这个产品的地基）

服务器**只存元数据**：谁、什么时候、允许什么。

**坚决不进服务器的东西**（一行都不进）：

| 不进的东西 | 为什么 |
|---|---|
| 记忆（事实 / 印象 / 话题段） | 是「我的人际关系内容」，撤不掉也不该给别人看 |
| 聊天记录 / 会话历史 | 最私密的东西 |
| 日记条目 | 同上 |
| 调用链（含原文与思维链） | 同上 |
| 提示内容 | 「隐蔽提示」的承诺就是收件方翻不出来 |
| 观察原始数据（坐标、锚点） | 坐标能还原你的全部生活 |

**唯一的例外**：`share_snapshot`（共享出去的行程聚合值）。
它能进服务器，是因为它是**用户主动开的、只有聚合值、可随时撤销**的——
敏感度跟上面那些不是一个量级。详见第四节。

---

## 二、为什么是 MySQL

仓库到现在**一个数据库都没有**，引入关系库意味着引入一类**新的真相源**——
这跟仓库「真相源是文件」的哲学有冲突，所以得说清楚值不值。
结论是**值**，而且只能是 MySQL。

### 2·一 为什么不是 SQLite（云端）

SQLite 的好处很实在：单文件、零运维、备份就是拷贝一个文件。
但这个产品的**写入特征**正好是 SQLite 最不擅长的：

| | SQLite | MySQL 8.0 (InnoDB) |
|---|---|---|
| 写并发 | **全库写锁**，写串行 | MVCC + 行级锁，**写不串行** |
| 多实例 | 只能靠共享文件（不适合） | 天生支持 |
| JSON | 存字符串 | **原生 JSON 列** |
| 部分唯一索引 | **原生支持** | 没有 → 要用生成列模拟 |

关键是这个产品会**持续写**：

- 共享行程聚合值：日常约 1.2 QPS
- 约会模式实时位置：约 33 QPS（10 万用户量级）
- 匹配码轮换、共享请求、约会邀请：零散但常有

SQLite 全库写锁意味着这些写会互相排队。
实测（本机，600 次/组，FULL 同步，UPSERT 覆盖式）：

| 同步级别 | 并发 | QPS | p50 | p99 |
|---|---|---|---|---|
| FULL | 1 | 2,844 | 0.33ms | 0.61ms |
| FULL | 8 | 2,023 | 0.32ms | 45ms |
| FULL | 32 | 641 | 0.35ms | **585ms** |
| NORMAL | 8 | 5,754 | 0.02ms | 4.33ms |

并发 32 时 p99 飙到 585ms——**写是串行的，排队会体现在尾延迟上**。
MySQL 的 InnoDB 是 MVCC + 行级锁，同一份数据上覆盖式写不排队。

余量方面：需求 33 QPS，SQLite 实测余量 60~1700 倍——
**纯从 QPS 看是够的**。选 MySQL 的理由不是「扛不住」，
而是「**并发写时尾延迟不炸**」以及「要能多实例」。

### 2·二 为什么不用 Postgres

不反对 Postgres，纯 MySQL 的理由：

1. **生成列 + 唯一索引**能模拟「部分唯一索引」——
   匹配码全局唯一、当前绑定唯一这两个不变量都靠它（见下）
2. **原生 JSON 列**——`share_setting.fields`、`share_snapshot.payload` 直接是 JSON
3. 运维面更窄：备份、监控、慢查询日志，MySQL 这套最熟
4. 没有理由需要 Postgres 独有的能力（GIS、分区、逻辑复制…）

### 2·三 设备域那个 SQLite 保留

设备域的 `memories/index/*.sqlite` **仍然是 SQLite**，而且不该动：

它是**派生索引**——随时能重建，坏了就删，**不是真相源**。
真相源是 `memories/**/*.md`（Markdown，人能读能改）。
云端库是另一回事：它是**权威**，存的是账号域的东西。

> 这两件事不要混：
> **设备域 SQLite = 派生索引（可丢）** ／ **云端 MySQL = 权威（不能丢）**

### 2·四 两个必须记住的 MySQL 限制

**（1）部分唯一索引要用生成列模拟。**

MySQL 没有「只对某部分行生效」的唯一索引。做法是加一个生成列，
让「不该参与约束的行」变成 NULL（NULL 不参与唯一约束）：

```sql
-- 匹配码：只有在用（issued/redeemed）的码才参与唯一约束
code_active VARCHAR(64) GENERATED ALWAYS AS (
    CASE WHEN state IN ('issued','redeemed') THEN code_digest ELSE NULL END
) VIRTUAL,
UNIQUE KEY ux_bind_active_code (code_active)
```

同一个码在「已结束」状态可以再次出现（历史留痕），
但只要还有一条在用，就撞不了——**这正是「所有用户的匹配码不得重复」要的行为**。

**（2）生成列必须用 VIRTUAL，不能用 STORED。**

实测（MySQL 8.0.46）：

```
STORED 生成列 + 外键级联 + 生成列引用了该外键列
  -> ERROR 1215 (HY000): Cannot add foreign key constraint
```

原因：级联删除/更新要改子表的外键列，
而 STORED 生成列的值就存在行里、跟着要变——InnoDB 处理不了。
VIRTUAL 列不入行，只在读时算，唯一索引照样管得住。

`binding.active_account_id` 正好撞上这条（它引用 `account_id`，
而 `fk_binding_account` 是 `ON DELETE CASCADE`），
所以 `binding` 用 VIRTUAL，`bind_request` 也统一用 VIRTUAL——
**一条规则，不留例外**，免得以后有人「顺手改成 STORED」把表建不出来。

### 2·五 连接约定

- 引擎 InnoDB，字符集 `utf8mb4`（emoji 要能存）
- 时间一律 `DATETIME(3)`，**存 UTC**
  → 连接建立时 `SET time_zone = '+00:00'`
  （服务器默认是 SYSTEM，跟着机器时区走——**这条必须由连接池强制**）
- `max_allowed_packet` 本机实测 64MB
  → 迁移包建议 ≤16MB，超出要改走分块上传（见第七节）

### 2·六 密码哈希

格式：`$scrypt$n$r$p$salt$hash`（跟 Unix 的做法一致，
参数写在串里，将来换算法不用改表结构）。
Python 侧用 `hashlib.scrypt`（标准库，不需要额外依赖）。

`account` 表另有两个字段做撞库防护：
`failed_logins`（连续失败次数）、`locked_until`（锁到什么时候，NULL = 没锁）。

---

## 三、十四张表

```
account          账号          手机号 + 密码哈希 + 失败计数
device           设备          member_id ↔ 账号（一个账号多台设备）
session          会话          刷新令牌的哈希

bind_request     配对请求      会合点。匹配码只存摘要
binding          绑定关系      当前跟谁绑着（权威）+ 历史
blocked_account  拉黑名单      解绑后不许再匹配

share_setting    共享设置      大开关 + 4 个小权限（跟账号绑定）
share_request    共享定位请求  请求 -> 对方授权
share_snapshot   共享快照      唯一进服务器的用户内容
date_invite      约会邀请      邀请 -> 对方答应
live_location    约会实时位置  覆盖式 + 短 TTL（轨迹存不下来）

migration_package 数据迁移包   服务器只见密文
relay_item       中转信箱      只投递不存储
rate_limit       限流          固定窗口计数器（防滥用）
```

### 关键不变量

1. **邀请码明文不落库**，只存 `code_digest`。
   跟 `core/relation.py` 同一规矩：状态文件被复制出去，码也不能直接用。

2. **刷新令牌只存哈希**。它跟密码同级别敏感。

3. **一个 `member_id` 只属于一个账号**。
   关系 id 由双方 member_id 派生（`sha256(sorted([my_id, peer_id]))[:16]`），
   两端各自算，结果一样——**服务器不参与派生**，
   它只负责回答「用这个码来的人是谁」。

4. **`relay_item` 取出即删**。信件是「此刻」的东西，
   服务端只是过手，不留历史。

5. **refresh 轮换，但留了 60 秒宽限期**。
   轮换有个经典故障：服务已经把新令牌发出去了，**响应却丢在半路**——
   这时 App 手里的旧令牌已经作废，用户就被踢下线了，
   跟「登录一次长期不用重登」直接矛盾。
   所以 `session` 里有 `prev_refresh_hash` / `prev_until`：
   宽限期内旧令牌还能用一次，超出就作废。
   **注销的会话不受这条例外保护**（revoked 就是 revoked）。

6. **`live_location` 结构上就存不下轨迹**。
   主键是 (owner, viewer)，这一对**永远只有一行**——
   想存轨迹得「一个 owner 多个时间点」，主键直接不允许。
   再加短 TTL（`expires_at`），过期即失效。
   写之前还要校验**存在已接受且未过期的约会邀请**。

   **但「过期」不等于「删掉」**：那一行留一小时（带 `stale` 标志）。
   因为对方手机上看到「没有位置」，可能是三种完全不同的事——
   TA 压根没开定位权限 / TA 手机关机了 / TA 静止不动（省电）。
   留着最后一条（哪怕陈旧）+ stale 标志，UI 才能说清区别。
   留的仍然只有**一行** —— 不是历史，更不是轨迹。

7. **一个账号只能有一条当前绑定**。
   `binding` 保留历史（解绑是加 `released_at`，不是删行），
   「当前唯一」由生成列 `active_account_id` + 唯一索引管住。
   → 解绑之后能再配对，没解绑时插第二行会被拒。

8. **拉黑是单向记录、双向生效**。
   A 拉黑 B 存一行，但 A 和 B **互相都不能再发起匹配**。
   拉黑同时会把 `binding` 那行也标成 released，
   并作废对方发来的、还在等我确认的请求。

9. **绑定是两行，解除要一起解**。
   A 绑 B 会插两行（A->B、B->A）。
   只解一边 = 单边状态，比没有更糟，所以解除必须在一个事务里做。

10. **匹配码只能被 redeem 一次**。
    已经被别人用掉的码，**不能**被第二个人再用 ——
    否则后来的人会把先来的那个覆盖掉，那个人就静默地丢了请求。

11. **限流靠 `rate_limit` 表**（不引入 Redis）。
    bucket = "<动作>:<主体>"，例如 `redeem:acc_xxx`。
    固定窗口：第一个请求定下 `window_start`，窗口内计数递增，
    窗口过期后重置。

---

## 三·五、共享设置为什么在账号域

「对方能看到我的哪些」是**权限设置**，而权限设置**跟账号绑定**——
换台手机、隔几天再打开，设置不该丢，也不该变成「另一台设备上的另一个开关」。

所以它在 `share_setting` 表（账号级），**不在设备域的本地文件里**。

设备域那个 `/v1/device-share` 保留，但降级成
「**单机形态**（没有账号时）用；有账号时以账号域为准」。

区分：
- **设置**（能不能看、看哪些）→ 账号域，跨设备一致
- **数据**（行程、锚点、坐标）→ 设备域，永远不上服务器

---

## 三·六、共享定位的授权怎么算

```
实际共享的项 = 我的设置(share_setting) ∩ 对方请求的项(share_request)
```

三层，缺一不可：

1. **对方批准过**（`share_request.state='approved'`）—— 否则没有授权
2. **我的大开关开着**（`share_setting.enabled`）—— 否则我不共享
3. **交集非空** —— 我开的项里，得有对方要的

**服务端裁剪，不指望客户端。**
一个（被攻陷的）客户端完全可能把不该传的项传上来，
所以写入前服务端**再裁一遍**，只保留授权交集里的项。
契约那边还有 `additionalProperties: false` 当第一道护栏。

**撤销授权 = 立刻删快照。**
留着不给了跟删掉看起来一样，但**留下的数据还在我们服务器上**。

> **方向别搞反**：`share_request(requester=想看的人, target=数据的主人)`。
> PUT（我写给对方）查的是 (requester=对方, target=我)；
> GET（我看对方的）查的是 (requester=我, target=对方)。
> 写反了不会报错，只会一直 403。

---

## 四、共享快照：唯一进服务器的用户内容

```
share_snapshot(owner_account_id, viewer_account_id, payload, updated_at)
```

盯死的几条：

- 只有**聚合值**（里程、停留时长、作息），**没有起终点**
- `places`（地点锚点）**只有用户自己开了才带**，默认关
- 撤销授权 → 这一行**立刻删**
- 每个 (拥有者, 查看者) 只有**最新一份**，**不留历史**（已定）

**实际共享的项 = 我的设置 ∩ 对方请求的项**（两边都要同意），
而且**服务端写入前再裁剪一遍** —— 不指望客户端只传该传的。
契约那边还有 `additionalProperties: false` 当第一道护栏
（payload 里多一个 `lat` 就整条请求被拒）。

为什么它能上而记忆不能：

> 记忆是「我的人际关系内容」，撤不掉也不该给别人看；
> 行程聚合是「我明确开的、聚合的、可撤销的」。
> 两者不是一个量级的东西。

---

## 五、接口（账号域契约见 [`contract/tc-account-v1.schema.json`](contract/tc-account-v1.schema.json)）

```
健康
  GET    /v1/health               版本握手

认证
  POST   /v1/auth/register        注册（手机号 + 密码，无短信验证码）
  POST   /v1/auth/login           登录
  POST   /v1/auth/refresh         换 access token（refresh 轮换）
  POST   /v1/auth/logout          注销（吊销该设备的全部会话）

我
  GET    /v1/me                   我：账号 + 设备 + 绑定状态
  PUT    /v1/me/profile           改个人资料（昵称等）

配对（会合点）
  POST   /v1/bind/request         申请一个匹配码（明文只返回这一次）
  POST   /v1/bind/redeem          用对方的匹配码发起匹配
  GET    /v1/bind/pending         待我确认的匹配请求（轮询兜底用）
  POST   /v1/bind/respond         确认 / 拒绝匹配请求
  GET    /v1/bind/stream          配对实时推送（SSE）
                                 事件：ready / bind_request / bind_result
  GET    /v1/bind                 当前的绑定关系
  DELETE /v1/bind                 解除绑定（不删记忆）
  POST   /v1/bind/block           拉黑（同时解除绑定）
  DELETE /v1/bind/block           取消拉黑
  GET    /v1/bind/block           我拉黑的人

共享定位（请求 -> 授权）
  GET    /v1/share/settings       共享设置
  PUT    /v1/share/settings       改共享设置
  POST   /v1/share/request        我请求对方共享
  GET    /v1/share/inbox          我收到的请求
  GET    /v1/share/outbox         我发出的请求
  POST   /v1/share/respond        同意 / 拒绝
  GET    /v1/share/snapshot       对方共享给我的聚合值
  PUT    /v1/share/snapshot       上传我的聚合值（设备域算好，App 传上来）

约会邀请
  POST   /v1/date-invite          发起约会
  GET    /v1/date-invites         收 / 发
  POST   /v1/date-invite/respond  答应 / 拒绝

约会实时位置（只留最新一条，短 TTL）
  PUT    /v1/live-location        上传我的当前位置
  GET    /v1/live-location        取对方当前位置

中转（只投递不存储）
  POST   /v1/relay/push           投递（提示、通知）
  GET    /v1/relay/inbox          取走（取走即删）
  DELETE /v1/relay/{id}           撤回

数据迁移（服务器只见密文）
  POST   /v1/migration/upload     上传迁移包
  GET    /v1/migration/{id}       迁移包的信息
  GET    /v1/migration/{id}/download 下载密文
  DELETE /v1/migration/{id}       删掉迁移包
```

数据**打包**在设备域（数据本来就在设备上，不该绕服务器）：

```
POST /v1/backup/export    { items: [...], passphrase } -> { package }
POST /v1/backup/import    { package, passphrase, items } -> { restored: {...} }
```

---

## 六、已知边界（写下来免得以后忘）

1. **迁移包大小**：`LONGBLOB` 单次上传受 `max_allowed_packet` 限制
   （本机实测 64MB）。建议 ≤16MB，更大要分块上传——**已知，未实现**。

2. **忘记密码没通道**：登录不用短信验证码 → 没有重置密码入口。
   （手机号 + 旧密码 / 人工申诉 / 改密码时才允许短信——**未定**。）

3. **配对要不要服务端代发短信**：未定。
   （不要短信验证码是**登录**的决策；配对用不用短信是另一件事。）

4. **共享快照粒度**：已定「每次覆盖」，不留历史。

5. **会话模型**：已定 JWT access + 可吊销的 refresh 会话表。

---

## 七、怎么验

```powershell
$env:MYSQL_PWD = "<密码>"                    # 密码不进仓库
node backend/tools/verify-schema.mjs          # 建临时库 -> 灌 DDL -> 实测约束 -> 删库
```

会实测 56 项：幂等性、手机号唯一、匹配码全局唯一（生成列）、
解绑后能再配对、拉黑双向生效、覆盖式写只留一行、级联删除范围、
DATETIME(3) 毫秒精度、1MB 密文包往返……
跑完自动 `DROP DATABASE`，**不碰用户自己的库**。
