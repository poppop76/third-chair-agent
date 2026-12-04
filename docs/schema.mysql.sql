-- 第三把椅子 · 服务端数据模型（MySQL 8.0）
--
-- 目标库：MySQL 8.0+（InnoDB / utf8mb4）
-- 字符集：utf8mb4（emoji 也要能存）
-- 时间：一律 DATETIME(3)，**存 UTC**（连接建立时 SET time_zone = '+00:00'）
--
-- 设备域那边（记忆索引）仍然是 SQLite —— 那是**派生索引**，
-- 本地文件、随时可重建，跟这个云端库不是一回事。
--
-- ============================ 最重要的边界 ============================
-- 记忆 / 聊天记录 / 日记 / 调用链 / 提示内容 / 观察原始数据
--   —— **一行都不进这个库**。
-- 服务器只存「元数据」：谁、什么时候、允许什么。
-- 唯一例外是 share_snapshot（共享的行程聚合值）：
--   它是**用户主动开的、可随时撤销的、只有聚合值没有坐标**的。
-- =====================================================================
--
-- 关于「不停写」的顾虑：
--   1. 写入量级本来就低（日常共享 1.2 QPS、约会实时 33 QPS @10 万用户）；
--   2. share_snapshot 是**覆盖式**的（主键 owner+viewer），
--      写 N 次和写 1 次结果一样 —— 写失败只是数据陈旧，**不会累积偏差**；
--   3. MySQL 的 InnoDB 是 MVCC + 行级锁，**不像 SQLite 那样把写串行化**，
--      所以「不停写」这件事在 MySQL 上根本不是问题。

SET NAMES utf8mb4;
SET FOREIGN_KEY_CHECKS = 1;

-- ---------------------------------------------------------------- 账号

CREATE TABLE IF NOT EXISTS account (
    id            VARCHAR(32)     NOT NULL,              -- acc_ + 12 hex
    phone         VARCHAR(32)     NOT NULL,              -- 登录名。规范化后存
    password_hash VARCHAR(255)    NOT NULL,              -- $scrypt$n$r$p$salt$hash
    status        VARCHAR(16)     NOT NULL DEFAULT 'active',  -- active | disabled
    failed_logins INT             NOT NULL DEFAULT 0,   -- 连续失败次数（撞库防护）
    locked_until  DATETIME(3)     NULL,                  -- 锁到什么时候；NULL = 没锁
    created_at    DATETIME(3)     NOT NULL,
    last_login_at DATETIME(3)     NULL,
    PRIMARY KEY (id),
    UNIQUE KEY ux_account_phone (phone),
    CONSTRAINT ck_account_status CHECK (status IN ('active','disabled'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 一个账号可以有多个设备（换手机、装两台）。
-- member_id 是本机的成员标识（u_ + 10 hex），与设备一一对应。
-- 关系 id 由双方 member_id 派生 —— 服务器不参与派生。
CREATE TABLE IF NOT EXISTS device (
    id            VARCHAR(32)  NOT NULL,          -- dev_ + 12 hex
    account_id    VARCHAR(32)  NOT NULL,
    member_id     VARCHAR(16)  NOT NULL,          -- u_ + 10 hex
    platform      VARCHAR(16)  NOT NULL,          -- android | ios | harmony
    display_name  VARCHAR(64)  NULL,              -- 对方看到的名字
    push_token    VARCHAR(512) NULL,              -- 推送令牌，可空
    created_at    DATETIME(3)  NOT NULL,
    last_seen_at  DATETIME(3)  NULL,
    PRIMARY KEY (id),
    UNIQUE KEY ux_device_member (member_id),
    KEY ix_device_account (account_id),
    CONSTRAINT fk_device_account FOREIGN KEY (account_id)
        REFERENCES account(id) ON DELETE CASCADE,
    CONSTRAINT ck_device_platform CHECK (platform IN ('android','ios','harmony'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 会话：刷新令牌的哈希入库，明文只在登录那一刻返回一次。
--
-- refresh **轮换**：每次换发新的，旧的作废。
--
-- **但留了一小段宽限期**（prev_refresh_hash / prev_until）：
--     轮换有个经典故障——服务已经把新令牌发出去了，
--     **响应却丢在半路**（地铁里断网）。这时 App 手里的旧令牌已经作废，
--     用户就被踢下线了，跟「登录一次长期不用重登」直接矛盾。
--     宽限期内，旧令牌还能用一次（换回一对新的）；
--     超出宽限期，它立刻作废。
--     代价：宽限窗口内旧令牌还有效；换来的是「丢一次响应不用重登」。
--
-- **这里不放宽「已撤销会话」的口子**：revoked_at 一填，
-- 宽限也救不回来（注销就是注销）。
CREATE TABLE IF NOT EXISTS session (
    id            VARCHAR(32)  NOT NULL,          -- ses_ + 12 hex
    account_id    VARCHAR(32)  NOT NULL,
    device_id     VARCHAR(32)  NOT NULL,
    refresh_hash  VARCHAR(255) NOT NULL,         -- $scrypt$...（密码级敏感）
    prev_refresh_hash VARCHAR(255) NULL,         -- 上一枚的哈希（宽限期内还能用一次）
    prev_until    DATETIME(3)  NULL,             -- 宽限期截止
    issued_at     DATETIME(3)  NOT NULL,
    expires_at    DATETIME(3)  NOT NULL,
    revoked_at    DATETIME(3)  NULL,
    PRIMARY KEY (id),
    KEY ix_session_account (account_id, revoked_at),
    KEY ix_session_device (device_id),
    CONSTRAINT fk_session_account FOREIGN KEY (account_id)
        REFERENCES account(id) ON DELETE CASCADE,
    CONSTRAINT fk_session_device FOREIGN KEY (device_id)
        REFERENCES device(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------------------------------------------------------------- 配对

-- 配对请求 = 会合点。
--
-- 为什么必须有服务器：匹配码只有**发行方**知道，
-- 而「对方拿着码来加入」这件事必须让发行方确认——
-- 否则任何人都能冒充 TA（单向扫码就绑定 = 被冒充）。
-- 服务器在这里的角色是**身份权威**：它确认「用这个码来的是谁」。
--
-- **匹配码明文不落库**，只存摘要（跟 core/relation.py 同一规矩）。
CREATE TABLE IF NOT EXISTS bind_request (
    id                 VARCHAR(32)  NOT NULL,     -- bnd_ + 12 hex
    issuer_account_id  VARCHAR(32)  NOT NULL,
    issuer_member_id   VARCHAR(16)  NOT NULL,
    code_digest        VARCHAR(64)  NOT NULL,     -- sha256("tc-invite:" + code)
    state              VARCHAR(16)  NOT NULL,     -- issued|redeemed|accepted|declined|expired
    issued_at          DATETIME(3)  NOT NULL,
    expires_at         DATETIME(3)  NOT NULL,
    attempts           INT          NOT NULL DEFAULT 0,
    redeemer_account_id VARCHAR(32) NULL,
    redeemer_member_id  VARCHAR(16) NULL,
    redeemer_device_id  VARCHAR(32) NULL,
    redeemed_at         DATETIME(3) NULL,
    peer_name           VARCHAR(64) NULL,         -- 对方给自己起的名字
    decided_at          DATETIME(3) NULL,
    -- **所有用户的匹配码不得重复。**
    --
    -- MySQL 没有「部分唯一索引」，用**生成列 + 唯一索引**实现：
    --   在用的码（issued/redeemed）        -> code_active = code_digest
    --   不在用的（accepted/declined/expired）-> code_active = NULL
    --                                            （NULL 不参与唯一约束）
    -- 等价于 SQLite 那边建的 partial unique index。
    --
    -- 内联进 CREATE TABLE（而不是后续 ALTER）——
    --   这样整份 schema 文件**可以重复执行**而不报错。
    -- 同样用 VIRTUAL（理由见 binding 表的注释）：
    --   生成列一律 VIRTUAL —— STORED 会和外键级联打架。
    code_active     VARCHAR(64) GENERATED ALWAYS AS (
        CASE WHEN state IN ('issued','redeemed') THEN code_digest ELSE NULL END
    ) VIRTUAL,
    PRIMARY KEY (id),
    UNIQUE KEY ux_bind_active_code (code_active),
    KEY ix_bind_issuer (issuer_account_id, state),
    KEY ix_bind_redeemer (redeemer_account_id, state),
    CONSTRAINT fk_bind_issuer FOREIGN KEY (issuer_account_id)
        REFERENCES account(id) ON DELETE CASCADE,
    CONSTRAINT fk_bind_redeemer FOREIGN KEY (redeemer_account_id)
        REFERENCES account(id) ON DELETE SET NULL,
    CONSTRAINT fk_bind_redeemer_device FOREIGN KEY (redeemer_device_id)
        REFERENCES device(id) ON DELETE SET NULL,
    CONSTRAINT ck_bind_state CHECK
        (state IN ('issued','redeemed','accepted','declined','expired'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 绑定关系（**权威在服务器**）。
--
-- 为什么需要这张表：
--     bind_request 只记「请求」，请求完成了，
--     **当前跟谁绑着**总得有人记 ——
--     而「已有匹配对象的人不得再匹配别人」这条规则正需要它。
--
-- 设备本地的 state/relation.json 是**本地副本**，
-- 换设备时从服务器同步过去；服务器这份是权威。
--
-- **这张表保留历史**（解绑是加 released_at，不是删行）：
--   「解除绑定 → 可以再匹配」这条规则要求**解绑后还能再插一行**，
--   所以主键不能是 account_id ——
--   得让「当前绑定唯一」这件事由**生成列**来管（见下）。
CREATE TABLE IF NOT EXISTS binding (
    id               VARCHAR(40) NOT NULL,       -- bnd_ + 12 hex（历史行 id）
    account_id      VARCHAR(32) NOT NULL,
    peer_account_id VARCHAR(32) NOT NULL,
    peer_member_id  VARCHAR(16) NOT NULL,
    relation_id     VARCHAR(32) NOT NULL,         -- 双方各自派生，这里存一份好查
    bound_at        DATETIME(3) NOT NULL,
    released_at     DATETIME(3) NULL,             -- 解除绑定了
    -- 「一个账号只能有一条**当前**绑定」——MySQL 没有部分唯一索引，
    --   用生成列模拟：
    --     生效中     -> active_account_id = account_id
    --     已解除     -> active_account_id = NULL（NULL 不参与唯一约束）
    -- 于是：解绑后能再插新行；没解绑时插第二行会被拒（唯一索引直接拒）。
    --
    -- **必须是 VIRTUAL，不能是 STORED**：
    --   InnoDB 不允许「STORED 生成列 + 引用了该列的级联外键」共存，
    --   建表直接报 1215（Cannot add foreign key constraint）。
    --   原因：级联删除/更新要改子表的外键列，
    --   而 STORED 生成列的值就存在行里、跟着要变 —— InnoDB 处理不了。
    --   VIRTUAL 列不入行，只在读时算 —— 唯一索引照样管得住。
    --   （实测：MySQL 8.0.46，backend/tools/verify-schema.mjs 守着这条。）
    active_account_id VARCHAR(32) GENERATED ALWAYS AS (
        CASE WHEN released_at IS NULL THEN account_id ELSE NULL END
    ) VIRTUAL,
    PRIMARY KEY (id),
    UNIQUE KEY ux_binding_active (active_account_id),
    KEY ix_binding_account (account_id, released_at),
    KEY ix_binding_peer (peer_account_id, released_at),
    CONSTRAINT fk_binding_account FOREIGN KEY (account_id)
        REFERENCES account(id) ON DELETE CASCADE,
    CONSTRAINT fk_binding_peer FOREIGN KEY (peer_account_id)
        REFERENCES account(id) ON DELETE CASCADE,
    CONSTRAINT ck_binding_not_self CHECK (account_id <> peer_account_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 拉黑名单。
--
-- 为什么需要：解绑之后双方默认**可以**再匹配，
-- 但如果其中一方明确不想再见到对方，就需要一个**服务器端**的否定名单。
--
-- 为什么放服务器不放设备：拉黑是**社交关系**，
-- 换手机、换设备、隔天再打开都不该让它失效 ——
-- 不然「解除绑定 → 重新匹配」就把拉黑绕过去了。
--
-- 存储是**单向记录**，但**效果双向**：
--   A 拉黑 B 这一行存在时，A 和 B **互相都不能再发起匹配**。
--   （查询时两个方向都查；双向拉黑就是两行。）
--
-- 拉黑和解绑是两件事：
--   解绑 = 解除关系，双方可以再匹配；
--   拉黑 = 否定关系，**双方都**不能再匹配。
--   所以拉黑一条记录时，必须**同时**把 binding 那行也标成 released。
CREATE TABLE IF NOT EXISTS blocked_account (
    account_id         VARCHAR(32) NOT NULL,   -- 拉黑的人
    blocked_account_id VARCHAR(32) NOT NULL,   -- 被拉黑的人
    created_at         DATETIME(3) NOT NULL,
    PRIMARY KEY (account_id, blocked_account_id),
    KEY ix_blocked_target (blocked_account_id),
    CONSTRAINT fk_block_owner FOREIGN KEY (account_id)
        REFERENCES account(id) ON DELETE CASCADE,
    CONSTRAINT fk_block_target FOREIGN KEY (blocked_account_id)
        REFERENCES account(id) ON DELETE CASCADE,
    CONSTRAINT ck_block_not_self CHECK (account_id <> blocked_account_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------------------------------------------------------------- 共享定位

-- 共享定位：**请求 -> 对方授权**，不是「我单方面开关」。
CREATE TABLE IF NOT EXISTS share_request (
    id                  VARCHAR(32) NOT NULL,    -- shr_ + 12 hex
    requester_account_id VARCHAR(32) NOT NULL,
    requester_member_id  VARCHAR(16) NOT NULL,
    target_account_id    VARCHAR(32) NOT NULL,
    fields               JSON        NOT NULL,    -- ["mileage","stays",...]
    state                VARCHAR(16) NOT NULL,
    created_at           DATETIME(3) NOT NULL,
    responded_at         DATETIME(3) NULL,
    expires_at           DATETIME(3) NOT NULL,
    PRIMARY KEY (id),
    KEY ix_share_target (target_account_id, state),
    KEY ix_share_requester (requester_account_id, state),
    CONSTRAINT fk_share_requester FOREIGN KEY (requester_account_id)
        REFERENCES account(id) ON DELETE CASCADE,
    CONSTRAINT fk_share_target FOREIGN KEY (target_account_id)
        REFERENCES account(id) ON DELETE CASCADE,
    CONSTRAINT ck_share_state CHECK
        (state IN ('pending','approved','declined','expired','revoked'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 共享设置（**权限设置，跟账号绑定**）。
--
-- 大开关 + 4 个小权限的当前值。
-- 为什么它必须在账号域而不是设备域：
--     权限跟账号绑定 —— 换台手机、隔几天再打开，
--     设置不该丢，也不该变成「另一台设备上的另一个开关」。
--     而行程的**原始数据**（坐标、锚点）仍然只在设备上。
--
-- 默认关：位置数据的敏感度决定这一项必须用户自己按。
CREATE TABLE IF NOT EXISTS share_setting (
    owner_account_id VARCHAR(32) NOT NULL,
    enabled          TINYINT(1)  NOT NULL DEFAULT 0,   -- 大开关
    fields           JSON         NOT NULL,              -- ["mileage","stays",...]
    updated_at       DATETIME(3)  NOT NULL,
    PRIMARY KEY (owner_account_id),
    CONSTRAINT fk_share_setting_owner FOREIGN KEY (owner_account_id)
        REFERENCES account(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 共享出去的行程聚合值。
--
-- 这是**唯一**进了服务器的用户内容，所以要盯死：
--   · 只有聚合值（里程、停留时长、作息），**没有起终点**
--   · places（地点锚点）只有用户自己开了才带
--   · 撤销授权 -> 这一行立刻删
--   · 每个 (拥有者, 查看者) 只有**最新一份**，不留历史
--
-- 为什么它能上服务器而记忆不能：
--   记忆是「我的人际关系内容」，撤不掉也不该给别人看；
--   行程聚合是「我明确开的、聚合的、可撤销的」。
--
-- **覆盖式写入**：主键是 (owner, viewer)，UPSERT 覆盖。
-- 写 N 次和写 1 次结果一样 -> 写失败只是数据陈旧，**不会累积偏差**。
CREATE TABLE IF NOT EXISTS share_snapshot (
    owner_account_id  VARCHAR(32) NOT NULL,
    viewer_account_id VARCHAR(32) NOT NULL,
    payload           JSON        NOT NULL,       -- 聚合值。不含坐标、不含起终点
    updated_at        DATETIME(3) NOT NULL,
    PRIMARY KEY (owner_account_id, viewer_account_id),
    CONSTRAINT fk_snapshot_owner FOREIGN KEY (owner_account_id)
        REFERENCES account(id) ON DELETE CASCADE,
    CONSTRAINT fk_snapshot_viewer FOREIGN KEY (viewer_account_id)
        REFERENCES account(id) ON DELETE CASCADE,
    CONSTRAINT ck_snapshot_not_self CHECK (owner_account_id <> viewer_account_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------------------------------------------------------------- 约会邀请

CREATE TABLE IF NOT EXISTS date_invite (
    id                 VARCHAR(32) NOT NULL,     -- din_ + 12 hex
    inviter_account_id VARCHAR(32) NOT NULL,
    inviter_member_id  VARCHAR(16) NOT NULL,
    invitee_account_id VARCHAR(32) NOT NULL,
    state              VARCHAR(16) NOT NULL,     -- pending|accepted|declined|expired
    minutes            INT         NOT NULL DEFAULT 180,   -- 约会持续多久
    -- 约会**开始时刻**。必须有它——
    --   一个没有开始时刻的约会是没法执行的，
    --   而且「什么时候能共享实时位置」全靠它。
    start_at           DATETIME(3) NOT NULL,
    -- 什么时候被答应的
    accepted_at        DATETIME(3) NULL,
    -- **约会窗口**的截止 = start_at + minutes。
    --   窗口开始 = start_at 提前 30 分钟（双方在路上了）。
    --   窗口内才允许共享实时位置（见 live_location 的准入）。
    session_expires_at DATETIME(3) NULL,
    created_at         DATETIME(3) NOT NULL,
    responded_at       DATETIME(3) NULL,
    -- 邀请**本身**的有效期（等对方答复用）。24 小时。
    expires_at         DATETIME(3) NOT NULL,
    PRIMARY KEY (id),
    KEY ix_date_invitee (invitee_account_id, state),
    KEY ix_date_inviter (inviter_account_id, state),
    CONSTRAINT fk_date_inviter FOREIGN KEY (inviter_account_id)
        REFERENCES account(id) ON DELETE CASCADE,
    CONSTRAINT fk_date_invitee FOREIGN KEY (invitee_account_id)
        REFERENCES account(id) ON DELETE CASCADE,
    CONSTRAINT ck_date_state CHECK
        (state IN ('pending','accepted','declined','expired'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------------------------------------------------------------- 约会实时位置

-- 约会模式：双方在地图上实时看到对方在哪。
--
-- 这是**原始坐标**，比 share_snapshot 的聚合值敏感得多。
-- 它能上服务器，是因为四条约束**同时**成立：
--   1. **双向授权** —— 必须有已接受且未过期的约会邀请才能写；
--   2. **只对一个人** —— 只写给那一对，不是广播；
--   3. **只留最新一份** —— 主键 (owner, viewer)，这一对永远只有一行；
--   4. **短 TTL** —— 行带 expires_at，过期即失效。
--
-- **第 3 条是结构性的**：想存轨迹就得「一个 owner 对多个时间点」，
-- 主键直接不允许 —— 轨迹不是「我们没记」，是**记不下来**。
--
-- 这也是为什么它跟 share_snapshot 是**两张表**：
--   share_snapshot  = 长期有效的聚合值（授权期内一直有效）
--   live_location   = 分钟级的原始坐标（过期即死）
-- 生命周期不同，权限检查不同，混在一张表里 TTL 会互相打架。
CREATE TABLE IF NOT EXISTS live_location (
    owner_account_id  VARCHAR(32) NOT NULL,
    viewer_account_id VARCHAR(32) NOT NULL,
    payload           JSON        NOT NULL,   -- {lat, lng, accuracy, at}
    updated_at        DATETIME(3) NOT NULL,
    expires_at        DATETIME(3) NOT NULL,   -- 短 TTL（分钟级）
    PRIMARY KEY (owner_account_id, viewer_account_id),
    KEY ix_live_expires (expires_at),
    CONSTRAINT fk_live_owner FOREIGN KEY (owner_account_id)
        REFERENCES account(id) ON DELETE CASCADE,
    CONSTRAINT fk_live_viewer FOREIGN KEY (viewer_account_id)
        REFERENCES account(id) ON DELETE CASCADE,
    CONSTRAINT ck_live_not_self CHECK (owner_account_id <> viewer_account_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------------------------------------------------------------- 数据迁移

-- 换设备时的迁移包。
--
-- **服务器只见密文**：明文从没离开过设备。
-- 流程：
--     旧设备 选内容 + 设口令 -> 设备域加密 -> 传密文上来
--     新设备 拉密文 -> 输口令 -> 解密 + AEAD 标签验证 -> 落本机
--
-- **服务器不知道口令**：
--     所以这里**没有口令哈希**——存了就等于给了离线爆破的靶子。
--     验证完全在客户端做（解密失败就是口令错）。
--
-- content 是密文。单个包建议 <= 16MB（受 max_allowed_packet 限制）；
-- 更大的包要改走**分块上传**（见 data-model.md 的已知边界）。
CREATE TABLE IF NOT EXISTS migration_package (
    id                VARCHAR(40) NOT NULL,      -- mig_ + 16 hex（不可枚举）
    owner_account_id  VARCHAR(32) NOT NULL,
    device_id         VARCHAR(32) NOT NULL,
    salt              VARCHAR(64) NOT NULL,      -- 加密盐（scrypt 用）
    nonce             VARCHAR(32) NOT NULL,      -- AES-GCM nonce（每个包独立）
    items             JSON        NOT NULL,      -- 包里有什么
    size_bytes        BIGINT      NOT NULL,
    -- 密文的 sha256。
    --
    -- 为什么要有它：
    --     网络重试会让**同一个包**被上传两次，
    --     于是服务器上留下两个一模一样的包，用户还得分不清该用哪个。
    --     有了它就能去重：**同一个内容只留一份**，重复上传返回同一个 id。
    --     （顺便也是「内容没被篡改」的旁证。）
    content_hash      CHAR(64)    NULL,
    content           LONGBLOB    NOT NULL,      -- 密文
    created_at        DATETIME(3) NOT NULL,
    expires_at        DATETIME(3) NOT NULL,
    downloaded_at     DATETIME(3) NULL,
    PRIMARY KEY (id),
    UNIQUE KEY ux_migration_content (owner_account_id, content_hash),
    KEY ix_migration_owner (owner_account_id, expires_at),
    CONSTRAINT fk_migration_owner FOREIGN KEY (owner_account_id)
        REFERENCES account(id) ON DELETE CASCADE,
    CONSTRAINT fk_migration_device FOREIGN KEY (device_id)
        REFERENCES device(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------------------------------------------------------------- 限流

-- 固定窗口计数器。
--
-- 为什么要有这张表（而不是引入 Redis）：
--     限流是**防滥用**，不是**性能**问题。它要挡的是：
--       · 拿匹配码来爆破（redeem 限流）
--       · 批量注册占号（register 限流）
--       · 撞库（login 按来源限流）
--     这几件事的量级都不大（每账号每分钟几次），
--     放进 MySQL 完全扛得住 —— InnoDB 的行级锁下，
--     一个主键上的自增就是一次 CAS。
--
--     真需要 Redis 的那天，触发条件是「写入 QPS 持续 >500」——
--     限流表的写入量远达不到那个量级。
--
-- bucket 命名： "<动作>:<主体>"，例如
--     redeem:acc_0123456789ab
--     register:13800138000
--     login:203.0.113.5
-- 主体自己选，**不要放明文口令**。
--
-- 窗口语义：固定窗口。第一个请求定下 window_start，
-- 窗口内 hits 递增；窗口过期后**重置**（不是滑动窗口）。
-- 代价是窗口边界可能放过 2 倍的量 —— 对防滥用来说可以接受。
CREATE TABLE IF NOT EXISTS rate_limit (
    bucket       VARCHAR(96)  NOT NULL,
    window_start DATETIME(3)  NOT NULL,
    hits         INT          NOT NULL DEFAULT 0,
    PRIMARY KEY (bucket),
    KEY ix_rate_window (window_start)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------------------------------------------------------------- 中转信箱

-- **只投递不存储**的信件。
--
-- 提示（隐蔽提醒）与各种通知走这里：
--   · 对方一取走就删（delivered_at 一填，行就没了）
--   · TTL 很短（分钟级）
--   · 拿走了也没关系 —— 它本来就是「此刻」的东西
--
-- 服务端只是**过手**，不保存内容历史。
-- 这是「隐蔽提示」那个承诺在服务端的落点：
-- 收件方不该能翻出「写给我的所有提示」。
CREATE TABLE IF NOT EXISTS relay_item (
    id            VARCHAR(32)  NOT NULL,         -- rly_ + 12 hex
    to_account_id VARCHAR(32)  NOT NULL,
    -- 谁投的。**可空**——有些通知是服务器自己发的（比如配对请求）。
    --
    -- 为什么要有它：
    --     DELETE /v1/relay/{id} 有两种语义，靠它区分：
    --       · 我是收件人 -> 确认消费（取走了，请删）
    --       · 我是发送人且还没被取走 -> 撤回
    from_account_id VARCHAR(32) NULL,
    kind          VARCHAR(32)  NOT NULL,         -- hint | notice | match_request | ...
    payload       JSON         NOT NULL,
    created_at    DATETIME(3)  NOT NULL,
    expires_at    DATETIME(3)  NOT NULL,
    delivered_at  DATETIME(3)  NULL,
    PRIMARY KEY (id),
    KEY ix_relay_to (to_account_id, delivered_at, expires_at),
    CONSTRAINT fk_relay_to FOREIGN KEY (to_account_id)
        REFERENCES account(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
