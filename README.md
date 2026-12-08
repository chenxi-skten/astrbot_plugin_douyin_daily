# 抖音日报（astrbot_plugin_douyin_daily）

每天定时用抖音小号刷推荐流，挑出精选视频分享到指定会话，可选地发表评论。

本插件**不做自己的登录**，直接复用 [astrbot_plugin_parser](https://github.com/Zhalstar/astrbot_plugin_parser)（万能解析）已经保存的抖音登录凭证，因此请先装好并登录万能解析。

---

## 功能

- **定时执行**：每天固定时间跑一次，默认 `21:00`，可配置。启动时不补跑当天已过的时间点。
- **单任务串行**：同一时刻只允许一个任务运行（`asyncio.Lock`），手动触发撞上定时任务时直接跳过。
- **刷推荐流**：用 Playwright 加载 cookie 打开抖音推荐流，每条随机停留 5~20 秒（可配），默认刷 10 条，记录标题、作者、链接。
- **分享日报**：从刷到的视频里挑 N 条（默认 3）发到指定会话。开启 `use_parser` 时会调用万能解析把视频直接发出来；否则发「标题 + 链接」文本。
- **评论（默认关闭）**：
  - `off`：不评论（默认）
  - `confirm`：用 LLM 按标题生成一句评论，先发给你确认，回复 `确认评论 <编号>` 才真正发出
  - `auto`：直接发出，每天上限默认 3 条，间隔随机 1~5 分钟
- **风控自保**：遇到验证码、滑块、「操作频繁」、登录失效，立即停止本次任务并私聊通知管理员，**不重试、不绕过**。全程随机延迟，执行次数和评论条数都有硬上限。

---

## 安装

### 1. 装依赖

在 AstrBot 的插件管理里安装本插件，或手动放进 `data/plugins/astrbot_plugin_douyin_daily/`，然后安装依赖：

```bash
pip install -r requirements.txt
```

### 2. 装浏览器内核（重要）

Playwright 需要单独的 Chromium 内核。**必须用 AstrBot 自己那个 Python 来装**，否则插件运行时找不到浏览器。

先确认 AstrBot 用的是哪个 Python：

```bash
# 在 AstrBot 的启动环境里执行
python -c "import sys; print(sys.executable)"
```

然后用**这个**解释器安装内核：

```bash
# Linux / macOS
/path/to/astrbot-python -m playwright install chromium

# Windows（假设 AstrBot 跑在某个 venv 里）
D:\path\to\AstrBot\.venv\Scripts\python.exe -m playwright install chromium
```

> 如果 AstrBot 跑在 Docker 里，要在**容器内**执行，并且可能需要额外装系统依赖：
> ```bash
> docker exec -it astrbot bash
> python -m playwright install --with-deps chromium
> ```

装完可以验证一下：

```bash
python -m playwright install --dry-run chromium
```

### 3. 准备登录凭证

本插件读取的是万能解析保存的凭证，路径为：

```
data/plugin_data/astrbot_plugin_parser/cookies/douyin_credential.json
```

如果这个文件不存在，先在任意会话里给机器人发：

```
解析登录 抖音
```

按提示扫码完成登录。凭证由万能解析写入，本插件只读不写。

### 4. 配置代理（可选但建议）

抖音对机房 IP 比较敏感。如果你的服务器在国内家宽之外，建议给浏览器配上代理，并**保证登录和刷视频走同一个出口**。

本插件默认「跟随万能解析的代理设置」：读取万能解析的「网络配置 → 代理地址」，以及抖音解析器条目的「使用代理」开关。这样登录用的出口和刷视频用的出口天然一致。

如果你想让本插件单独走另一个代理，把「跟随万能解析插件的代理设置」关掉，再填「手动代理地址」。

### 5. 绑定日报接收会话

在**想收到日报的那个会话**（群聊或私聊）里，由管理员发送：

```
抖音日报 绑定
```

插件会记住这个会话。之后每天的日报都发到这里。

---

## 指令

所有指令都仅限管理员（`filter.PermissionType.ADMIN`）。

| 指令 | 说明 |
| --- | --- |
| `抖音日报 立即执行` | 立刻跑一次（计入当天次数上限） |
| `抖音日报 状态` | 查看开关、定时、今日次数、评论模式、绑定会话、凭证状态、代理 |
| `抖音日报 开启` | 启用定时任务 |
| `抖音日报 关闭` | 停用定时任务（手动「立即执行」仍可用） |
| `抖音日报 绑定` | 把当前会话设为日报接收目标 |
| `确认评论 <编号>` | `confirm` 模式下确认发出评论，支持一次多个编号，如 `确认评论 1 2` |

---

## 配置说明

配置项全部在 `_conf_schema.json`，可在 AstrBot 的插件配置页里改。要点：

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `enabled` | `true` | 定时任务开关 |
| `schedule.time` | `21:00` | 每天执行时间（`HH:MM`） |
| `schedule.max_runs_per_day` | `3` | 每天最多执行次数（含手动） |
| `browse.video_count` | `10` | 每次刷取条数 |
| `browse.dwell_min_seconds` / `dwell_max_seconds` | `5` / `20` | 单条随机停留区间 |
| `browse.headless` | `true` | 无头模式；排查问题时可关掉看窗口 |
| `share.target` | 空 | **不要手填**，用 `抖音日报 绑定` 写入 |
| `share.pick_count` | `3` | 每天分享条数 |
| `share.use_parser` | `true` | 用万能解析发送视频 |
| `comment.mode` | `off` | `off` / `confirm` / `auto` |
| `comment.max_per_day` | `3` | 评论硬上限 |
| `comment.interval_min_seconds` / `interval_max_seconds` | `60` / `300` | 评论间隔区间 |
| `network.follow_parser_proxy` | `true` | 跟随万能解析的代理 |
| `network.proxy` | 空 | 手动代理（仅在未跟随时生效） |
| `risk_control.notify_admin` | `true` | 异常时私聊通知管理员 |
| `risk_control.page_timeout_seconds` | `45` | 页面加载超时 |

配置里填错的值不会让任务静默失效：时间格式错误会回退到 `21:00`，区间上下限写反会自动交换，未知的评论模式按 `off` 处理，这些都会在日志里留一条警告。

---

## 风控与安全

本插件的设计前提是：**小号可以损失，但不能因为激进而被封**。

- 遇到验证码 / 滑块 / 「操作频繁」/ 登录失效 → 立即停止，私聊通知管理员，当天不再重试。
- 每条视频停留时间在配置区间内随机，翻页用滚轮 + 随机停顿，评论之间也有随机间隔。
- 每日执行次数、每日评论条数都是硬上限，写进 `state.json` 跨重启生效。
- 评论内容会过一遍规则检查：含链接、`@`、手机号、邮箱、微信/QQ 引流、广告词的一律拒绝发送。
- 凭证、代理账号、会话 ID **不会**写进日志；`data/`、`cookies/`、`state.json`、`*credential*.json` 都在 `.gitignore` 里。

---

## 数据文件

| 路径 | 内容 |
| --- | --- |
| `data/plugin_data/astrbot_plugin_douyin_daily/state.json` | 当天执行次数、评论次数（跨重启计数） |
| `data/plugin_data/astrbot_plugin_parser/cookies/douyin_credential.json` | 抖音登录凭证（由万能解析写入，本插件只读） |

---

## 常见问题

**提示「未找到抖音登录凭证」**
先在万能解析里发 `解析登录 抖音` 扫码登录。确认
`data/plugin_data/astrbot_plugin_parser/cookies/douyin_credential.json` 存在。

**提示「登录已失效」**
cookie 过期了。重新发一次 `解析登录 抖音`。

**浏览器启动失败 / 找不到 Chromium**
没装内核，或者装到了另一个 Python 上。用 AstrBot 自己的解释器执行
`python -m playwright install chromium`（见上文「装浏览器内核」）。

**日报没发出来**
先 `抖音日报 状态` 看「绑定会话」是否为空。为空就在目标会话里发一次 `抖音日报 绑定`。

**评论一直是「未找到评论框」**
大概率是登录态失效，抖音在未登录时不会渲染评论输入框。重新扫码登录后再试。

---

## 已知限制

- 只在**无头 Chromium** 下验证过；有头模式未做专门测试。
- 抖音前端使用哈希 class 名，本插件的选择器锚定在 `data-aweme-id`、`data-e2e` 和封面图的 `alt` 上，但仍可能随抖音改版失效。失效时 `抖音日报 状态` 里的「共刷到 N 条」会是 0。
- 评论走的是 UI 操作（点评论框 → 输入 → 点发送），不做接口逆向。抖音的评论组件对未登录会话不渲染，因此评论功能强依赖有效登录态。
- 未在真实扫码登录的账号上做过完整端到端验证（见仓库的验证说明）。

---

## 开发

```bash
pip install -r requirements.txt
pip install pytest pytest-asyncio

# 离线单测，不需要浏览器和网络
python -m pytest tests -q
```

测试覆盖：调度与 `next_run_at` 边界、`asyncio.Lock` 并发互斥、每日次数/评论上限、配置解析与容错、风控关键词识别、评论规则过滤、指令注册与管理员权限、日报渲染。

---

## 许可

与上游 AstrBot 生态保持一致。
