# 第三把椅子 · 账号域服务

服务器侧的服务。负责**身份与关系**，以及「只投递不存储」的中转。

跟设备域服务（`backend/`）是**两个东西**：

| | 设备域（`backend/`） | 账号域（本目录） |
|---|---|---|
| 跑在哪 | **手机里**（打包进 App） | **服务器** |
| 装什么 | 记忆 / 聊天 / 日记 / 调用链 | 账号 / 设备 / 会话 / 配对 / 共享 / 邀请 / 信箱 |
| 契约 | `tc-api-v1`（29 个端点） | `tc-account-v1`（36 个端点） |
| 存储 | 本地文件 + SQLite 派生索引 | **MySQL 8.0** |

---

## 跑起来

```powershell
$env:MYSQL_PASSWORD = "<密码>"        # 密码只从环境变量来
$env:TC_JWT_SECRET  = "<随机长串>"    # 生产环境**不许**兜底生成
$env:MYSQL_DATABASE = "third_chair"
npm install
node src/server.ts
```

环境变量：

| 变量 | 默认 | 说明 |
|---|---|---|
| `TC_ACC_HOST` | `127.0.0.1` | 监听地址。对外暴露靠反向代理 |
| `TC_ACC_PORT` | `8080` | 端口。`0` = 随机端口（测试用） |
| `TC_JWT_SECRET` | 空 | **必填**（生产环境空了就直接不启动） |
| `TC_ACCESS_TTL_SEC` | `900` | access token 有效期（15 分钟） |
| `TC_REFRESH_TTL_SEC` | 90 天 | refresh token 有效期 |
| `TC_REFRESH_GRACE_SEC` | `60` | refresh 轮换的宽限期 |
| `TC_MAX_FAILED_LOGINS` | `5` | 连错几次锁账号 |
| `TC_LOCK_MINUTES` | `15` | 锁多久 |
| `MYSQL_HOST` / `MYSQL_PORT` | `127.0.0.1` / `3306` | 数据库 |
| `MYSQL_USER` / `MYSQL_PASSWORD` | `root` / 空 | 数据库账号 |
| `MYSQL_DATABASE` | `third_chair` | 库名 |
| `MYSQL_POOL_SIZE` | `10` | 连接池大小 |
| `TC_CONTRACT_FILE` | 仓库的账号域契约 | 契约路径 |
| `TC_LOG_LEVEL` | `info` | 日志级别 |

---

## 现在的进度：**36 / 36 —— 全部做完了**

| 组 | 端点 | 做什么 |
|---|---|---|
| 认证 | 7 | 注册 / 登录 / 刷新 / 注销 / 我 / 改资料 / 健康检查 |
| 配对 | 6 | 签发匹配码 -> 对方用码来 -> 发起方弹窗确认 -> 双方绑定 |
| 拉黑 | 3 | 解绑后不许再匹配（单向记录、双向生效） |
| 共享定位 | 8 | 请求 -> 对方授权 -> 共享聚合值（**只有聚合值，没有坐标**） |
| 约会邀请 | 3 | 发起约会 -> 对方答应 -> **约会窗口**打开 |
| 中转信箱 | 3 | 只投递不存储；对方取走即删 |
| 数据迁移 | 4 | 换设备：**服务器只见密文**，不知道口令 |
| 约会实时位置 | 2 | 只留最新一条、分钟级 TTL；**坐标服务端降精度** |

### 几条贯穿全局的规矩

**1. 授权 = 交集，不是「对方要什么就给什么」。**

共享行程：
```
实际共享的项 = 我的设置(share_setting) ∩ 对方请求的项(share_request)
```

三层，缺一不可：**对方批准过** + **我的大开关开着** + **交集非空**。

而且**服务端裁剪，不指望客户端**：写入前服务端再按交集裁一遍。
契约那边还有 `additionalProperties: false` 当第一道护栏
（payload 里多一个 `lat`/`lng` 就整条请求被拒）。

**2. 原始坐标是最敏感的数据，门槛最高。**

实时位置要**开着的约会窗口**才行；服务端还会**降精度**
（3 位小数，约 100 米），`accuracy` 一起抬到不低于降精度后的量级。

**3. 匹配码和关系 id 必须跟 Python 那边一模一样。**

`src/invite.ts` 是跨边界的真相源，
`test/invite.test.ts` 用 **Python 那边真跑出来的向量**盯着。
（曾经错过一次：TS 少写了 `rel_` 前缀，两端会算出两个不同的关系。）

**4. 「取走即删」不能真的取走就删。**

那样客户端取到一半崩了，那几条就**永远丢了**。
所以：GET 是**只读**的（客户端按 id 去重），删除发生在**确认消费**那一步；
「不留历史」靠**分钟级清理**兑现。

**5. 一切写操作幂等。**

移动端网络重试是常态：redeem / respond / unbind / block /
请求共享 / 约会邀请 / 上传迁移包，全都幂等。

## 基座已经铺好的部分

下一轮写 handler 就是薄薄一层，因为底下的东西都齐了：

| 文件 | 提供什么 |
|---|---|
| `src/repo/account.ts` | 账号 / 设备 / 会话 |
| `src/repo/relate.ts` | 配对请求 / 绑定 / 拉黑 |
| `src/repo/share.ts` | 共享设置 / 共享请求 / 共享快照 |
| `src/repo/date.ts` | 约会邀请 / 实时位置（含**准入门**查询） |
| `src/repo/relay.ts` | 中转信箱 |
| `src/repo/migration.ts` | 迁移包 |
| `src/routes/registry.ts` | 端点覆盖登记表 |
| `src/router.ts` | 契约驱动的路由 + 入参出参校验 |

### 共享定位的授权怎么算

```
实际共享的项 = 我的设置(share_setting) ∩ 对方请求的项(share_request)
```

三层，缺一不可：**对方批准过** + **我的大开关开着** + **交集非空**。

而且**服务端裁剪，不指望客户端**：写入前服务端再按交集裁一遍。
契约那边还有 `additionalProperties: false` 当第一道护栏
（payload 里多一个 `lat`/`lng` 就整条请求被拒）。

### 一个必须记住的坑

**mysql2 会自动把 JSON 列解析成 JS 值。**

`share_setting.fields` 取回来是**数组**，不是字符串；
`share_snapshot.payload` 取回来是**对象**。
再 `JSON.parse` 一次会炸（数组会被 toString 成 `"a,b"`）。

这个坑是 `test/schema-roundtrip.test.ts` 逮到的——
它把 13 张表真写真读一遍，所以类型和现实对不上的时候立刻就红。

---

## 几条贯穿全局的规矩

**1. 端点表从契约抽，不手写。**
手写的清单和 schema 一定会漂——schema 加了端点，代码没加，
宿主调过去就 404，而且没有任何东西会报错。

**2. 出参也按契约校验。**
跨语言边界上，**沉默的失败比报错的失败更糟**。
契约改了字段名，代码照单全收，宿主就会拿到 `undefined` 然后显示空白——
而这一切没有任何一处报错。

**3. 令牌。**
access 是自签 JWT（HS256，15 分钟），**不查表**就能验签。
refresh 是不透明随机串（90 天），**只存哈希**，每次刷新都轮换。
子密钥从一个主密钥派生（`TC_JWT_SECRET`），
JWT 签名和 refresh 加盐**不用同一把**。

**4. 口令只存 scrypt 哈希**，格式 `$scrypt$n$r$p$salt$hash`——
参数写在串里，换算法不用改表结构。

**5. 全部参数化查询**。手机号、昵称都是用户输入，拼进 SQL 就是注入。

**6. 时间一律 UTC**。连接建立时 `SET time_zone = '+00:00'`——
服务器默认是 SYSTEM（跟着机器时区走），不钉死的话
同一条记录在不同时区的机器上读出来差几小时。

**7. 日志不记正文、不记凭据**。口令、令牌、哈希一律不进日志。

---

## 测

```powershell
$env:MYSQL_PASSWORD = "<密码>"
npm test
```

- `test/unit.test.ts` —— 纯函数：JWT、口令、id、关系 id、手机号规范化
- `test/auth.e2e.test.ts` —— **真服务 + 真 MySQL**
  （建临时库 → 灌 `docs/schema.mysql.sql` → 起服务 → 跑流程 → 删库）

端到端测试**不用 mock 库**：这个服务一半的价值就在跟 MySQL 的配合——
生成列模拟的部分唯一索引、级联删除、UTC 时区、`DATETIME(3)` 的取回形态，
mock 一个都测不出来。

---

## 数据库

DDL 在 [`../docs/schema.mysql.sql`](../docs/schema.mysql.sql)（13 张表）。
约束行为由 [`../backend/tools/verify-schema.mjs`](../backend/tools/verify-schema.mjs)
实测守着（64 项）：

```powershell
$env:MYSQL_PWD = "<密码>"
node ../backend/tools/verify-schema.mjs
```
