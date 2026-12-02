# 凭证处理约定

**一句话：仓库里永远不出现明文凭证。**

不是「尽量避免」，是「一条都不许有」。凭证一旦进了 Git 历史，
删掉文件不算数——`git log` 里还在，而且那份历史是可以被克隆的。

---

## 一、什么算「凭证」

| 类别 | 例子 |
|---|---|
| 模型 API Key | `sk-...`、DeepSeek / MiniMax / 通义 / 豆包的 key |
| 云厂商 | AWS `AKIA...`、腾讯云 `AKID...`、阿里云 `LTAI...` |
| 代码托管 | GitHub `ghp_` / `gho_` / `ghs_` / `github_pat_` |
| 第三方服务 | Slack、Stripe、SendGrid、Sentry、Firebase |
| 设计工具 | Pixso、���图云、Figma |
| 私有证书 | `-----BEGIN ... PRIVATE KEY-----` |
| 授权头 | `Authorization: Bearer <长串>`、`Token: <长串>` |
| 连接串 | `postgres://user:pass@host`、`mongodb://user:pass@` |

**判断标准不是「它像不像密钥」，而是「它能不能被用来冒充你」。**
一条写死在代码里的连接串，比一个明显的假 key 危险得多。

---

## 二、三道防线

### 第一道：`.gitignore`（拦住绝大多数）

```
.env              本机环境变量
*.env.*
!.env.example    例外：模板里只有占位符，没有真值
state/keyring.bin DPAPI 加密的保管库
*.pem *.key *.p12 *.pfx
secrets/ credentials*
dsh-plugins/      设计工具插件（含明文 Token）
memories/ state/ logs/ hint_channel/    私密内容
```

> 注意：`state/keyring.bin` 是 **DPAPI 加密**的，机器绑定，
> 换机就解不开——但它依然不进版本库：
> 「解不开」不等于「没泄露」，密钥材料本身不该被传出去。

### 第二道：`tools/scan_secrets.py`（抓 `.gitignore` 漏掉的）

`.gitignore` 只挡**未跟踪**的文件。有人 `git add -f`、或者把 key
写进一个会被跟踪的源文件里，它就挡不住了。所以要有第二道。

```bash
python tools/scan_secrets.py            # 扫工作区 + git 历史
python tools/scan_secrets.py --staged   # 只扫「即将提交的内容」
```

它做三件事：

1. **已知格式**：各家 API Key 的固定前缀与长度（高置信，报 ERROR）
2. **高熵字符串**：随机-looking 的长串（可能是没被收录的格式），
   熵低于阈值就放过，避免把哈希、base64 图片当成密钥
3. **连接串 / 授权头**：`Bearer`、`Token:`、`://user:pass@` 这类形状

**误报怎么办**：写进 `tools/scan_secrets.py` 的 `ALLOWLIST`，
每条都要写清楚**为什么**是安全的（例：测试里的假 key）。

### 第三道：提交时检查（最关键的一道）

`.gitignore` 挡不住「已经 `git add` 进暂存区」的文件。
所以提交前必须再查一次**暂存区里的内容**：

```bash
python tools/scan_secrets.py --staged
```

把它挂进 `pre-commit`：

```bash
# .git/hooks/pre-commit
#!/bin/sh
python tools/scan_secrets.py --staged || exit 1
```

或者在 CI 里跑同一个命令——`--staged` 换成工作区全扫。

---

## 三、密钥放哪

| 场景 | 放哪 | 为什么 |
|---|---|---|
| 模型 API Key | **DPAPI 保管库**（`state/keyring.bin`） | 机器绑定，明文不落盘、不进版本库 |
| 需要环境变量时 | `.env`（本地）+ `.env.example`（进版本库） | 例外文件只写占位符 |
| 配置引用 | `api_key_env = "TC_DEEPSEEK_API_KEY"` | 配置里**只有变量名**，没有值 |

存进保管库：

```bash
python tools/set_key.py deepseek sk-xxxx
```

读的时候是这条链：

```
config.toml (只写变量名)
   -> .env（本机，被 gitignore）
   -> DPAPI 保管库（首选，机器绑定）
```

**配置文件的优先级陷阱**：很多人把 key 直接写进 `config.toml`，
因为它「不叫 .env 所以应该没事」。所以本项目的扫描工具
**也扫 `config.toml`**，而且 `api_key` / `token` / `secret`
这类字段名后面的值会被当成密钥。

---

## 四、真泄露了怎么办

按顺序，别跳步：

1. **先作废**：去供应商后台把 key 删掉/重置。
   这是唯一能真正止血的动作。删文件只是让「还在」变成「看不见」。
2. **再换新**：重新签发一把，写进保管库。
3. **再清历史**：
   ```bash
   # 推荐
   git filter-repo --path .env --invert-paths
   # 或（更彻底，但会改写所有 commit id）
   git filter-branch --force --index-filter \
     'git rm --cached --ignore-unmatch .env' --prune-empty -- --all
   ```
4. **强推**：`git push --force-with-lease`
5. **通知**：如果这把 key 有权限访问用户数据，要按供应商的流程报备。

> ⚠️ 改写历史会让所有 commit id 变化，
> 别人需要重新 clone。已经推出去的仓库，要先在 GitHub 上
> 联系支持处理（fork 与 PR 里的旧对象可能还存在）。

---

## 五、CI 里怎么接

```yaml
- name: 扫凭证
  run: python tools/scan_secrets.py

- name: 扫暂存区（防止绕过 .gitignore）
  run: python tools/scan_secrets.py --staged
```

再加上 GitHub 自带的 **Settings → Code security → Secret scanning**
与 **Push protection**：前者会持续扫历史并告警，
后者会在 push 时直接阻止（但**只覆盖 GitHub 认得的格式**，
所以本地这道扫描不能省）。

---

## 六、当前仓库的状态

- `git log -p --all` 全历史扫描：**无明文凭证**
- `state/keyring.bin`、`.env`、`memories/`、`state/`、`logs/`、
  `hint_channel/`、`dsh-plugins/`：全部已被 `.gitignore` 排除
- 提交前扫描：`tools/scan_secrets.py`
