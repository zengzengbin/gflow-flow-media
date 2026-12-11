---
name: gflow-flow-media
description: 调用本机 gflow-cli 通过 Google Flow（flow.google）生成 Veo/Omni 视频与 Imagen/Nano Banana 图片，支持低积分阈值才切号的粘性选号，并按需通过浏览器在 Google Flow Music（Lyria）生成配乐。仅在用户要求用 gflow / Google Flow 生视频生图、Flow Music 配乐、查 Flow 积分或调用 /gflow-flow-media 时触发。
---

# Google Flow 媒体生成（`gflow` CLI 轻量模式）

仅在用户显式要求使用 `gflow` / `Google Flow` 生成视频、图片或查询 Flow 积分时使用本技能。

## 核心约束

1. **绝不挂载 `gflow` MCP Server**：全程在终端调用本机 `gflow` 命令，保持平时 0 上下文占用。
2. **统一代理出口、单号串行与扣分上限**：
   - `%LOCALAPPDATA%\ffroliva\gflow-cli\.env` 已配置 `GFLOW_CLI_BROWSER_PROXY=http://127.0.0.1:7897` 与默认 `GFLOW_CLI_MAX_CREDITS=30`。每次调 `gflow` 前保持 `HTTP_PROXY` / `HTTPS_PROXY` 指向同一代理端口，并清理 `NO_PROXY` 中会导致 `httpx` 报错的 `[::1]`。
   - **同 `--profile` 严禁并发**：Chromium 拒绝同 profile 双开持久化上下文，并发会崩溃或锁死（exit 11）；需并行时必须分配不同 `--profile`。
   - **用户积分充足**：调用高规格视频（如 `omni-1.2` 720p 或长秒数）时加 `--no-max-credits`（或 `--max-credits 150`），避免被 30 分默认上限拦截（exit 45）。
3. **粘性账号 + 低阈值才切号（默认 `< 100` 才切）**：
   - 除非用户指定 `--profile <名>`，否则调用 `pick_profile.py` 坚持使用当前默认账号；会话过期时先尝试无头 `gflow auth renew`，**仅当当前账号积分 `< 100` 或彻底失效时才全量扫号并切到最高分备选号**，避免频繁切号引发风控。
4. **默认旗舰模型与真实计费机制（不降档省分）**：
   - **生图首选**：`--model nano3`（Nano Banana 3 / `BELUGA_THINKING_MED`，最多 14 张参考图；关键定妆/首帧加 `--thinking-level high`）。**生图走按模型每日独立配额，不扣视频积分**（实测确认）；若单日配额触顶，批量图备选 `--model nano2`。
   - **视频首选**：`--model omni-1.2 --resolution 720p --no-max-credits`（当前线上最强在役模型，3–15s，最多 7 张参考图；**带 `--end-frame` 时 `--duration` 最高 10s**，超过 10s 会静默丢弃尾帧并按单首帧扣费；传 `--duration` 必须显式配 `--model`，否则默认绑 `veo-lite` 报 exit 2）。需要更高清时再调 `gflow video upscale`。
   - **停服与受限回退**：`veo-fast` / `veo-quality` / `omni-flash` 均已于 2026-12-07 停服；仅在 `video chain` 等当前仅接受 Veo 3.1 的命令时才用 `--model veo-lite`（8s，最多 3 张参考图）。执行前可用 `gflow models` 核对在役列表。
5. **产物强制落当前项目区 + 项目与 UUID 复用**：
   - 每次生图和生视频**必须显式传入当前工作区/项目目录路径**，严禁省略导致产物散落全局默认目录：单文件用 `--out-file <路径>`（Flow 生图实际返回 JPEG，`gflow` 按 MIME 存 `.jpg`，读取 `--json` 的 `local_path` 为准），目录用 `--out <目录>`（image）/ `--out-dir <目录>`（video）；**注意 `-o/--output` 是输出格式（`json|table|id`）不是路径**。
   - 多镜头批量制作前先用 `gflow project create --name "<项目名>" --json` 创建项目（勿用占位生成建项目），后续全程传 `--project <id>`（或设置会话级 `GFLOW_CLI_PROJECT=<id>`）。
   - 复用已有参考图时**直接传原始路径或同项目 `media_name` UUID**（免重传），严禁复制冗余副本（复制的新路径容易触发上传校验/exit 46）。
6. **绝不盲目重跑（防双倍扣分）**：
   - Flow 服务端不支持取消已提交任务（`cancel.server: no`）。遇到 `exit 7`（结果未知）或 `exit 9`（`TransportTimeoutError` 排队超时），任务可能仍在 Flow 后台渲染——**先查 `gflow data media <id> --check -o json` 或核对项目状态再决定是否重跑**。
   - 读 `--json` 错误信封里的 `charged`（`yes`/`no`/`maybe`）和 `next_action`（`retry`/`reconcile`/`reauth`/`consent`）决策。

## 标准工作流

### 1. 获取当前粘性账号（带 15 分钟缓存，低于 100 才切号）

```powershell
python "%USERPROFILE%\.gemini\config\skills\gflow-flow-media\scripts\pick_profile.py" --json
```

- 默认只查当前粘性号，余额 `>= 100` 直接复用；遇会话过期自动尝试一次 `gflow auth renew`；遇 429/503 限流或账号占用直接报错止损，不连环扫号。
- 常用参数：`--refresh`（跳过缓存刷新当前号）、`--refresh-all`（全量重扫全部号）、`--switch-below <阈值>`、`--allow-zero`（仅纯生图/免视频积分场景用）。

### 2. 设置同出口代理与项目

```powershell
$env:HTTP_PROXY = "http://127.0.0.1:7897"
$env:HTTPS_PROXY = "http://127.0.0.1:7897"
$env:NO_PROXY = "localhost,127.0.0.1"

# 多镜头项目先建项目，记录 project_id 供本集全程复用
gflow project create --name "<项目名>" --profile <profile> --json
```

### 3. 执行生成（旗舰默认命令）

- **生图（默认旗舰 `nano3`，0 视频积分 / 独立日配额）**：
  ```powershell
  # 文生图（关键定妆/首帧加 --thinking-level high；单文件传 --out-file，目录传 --out）
  gflow image t2i "<提示词>" --model nano3 --thinking-level high --project <project_id> --profile <profile> --aspect 9:16 --out-file "<项目路径>.jpg" --json
  # 图生图 / 多参考一致性（nano3 最多 14 张参考图；优先传原始路径或同项目 media_name UUID）
  gflow image i2i "<提示词>" --ref "<原图路径或UUID>" --model nano3 --project <project_id> --profile <profile> --aspect 9:16 --out-file "<项目路径>.jpg" --json
  # 生图超分（2k / 4k，4k 需 Ultra）与 Nano Banana 3 图层分离（背景 + 透明 RGBA，0 视频积分）
  gflow image upscale "<media_id>" --scale 2k --project <project_id> --profile <profile> --out "<项目目录>" --json
  gflow image layers "<路径或UUID>" --project <project_id> --profile <profile> --out-dir "<项目目录>" --json
  ```
- **生视频（默认旗舰 `omni-1.2` + `720p`）**：
  ```powershell
  # 文生视频（3–15s，超 10s 需 Google AI 套餐）
  gflow video t2v "<提示词>" --model omni-1.2 --resolution 720p --duration 6 --no-max-credits --project <project_id> --profile <profile> --aspect 9:16 --out-dir "<项目目录>" --json
  # 首帧 / 首尾帧驱动（带 --end-frame 时 --duration 最高 10s）
  gflow video i2v --initial-frame "<首帧路径或UUID>" --end-frame "<尾帧路径或UUID>" "<动作提示词>" --model omni-1.2 --resolution 720p --duration 6 --no-max-credits --project <project_id> --profile <profile> --aspect 9:16 --out-dir "<项目目录>" --json
  # 多参考图（r2v，omni-1.2 最多 7 张局部参考图）
  gflow video r2v "<提示词>" --ref "<图1>" --ref "<图2>" --model omni-1.2 --resolution 720p --duration 6 --no-max-credits --project <project_id> --profile <profile> --aspect 9:16 --out-dir "<项目目录>" --json
  # 视频编辑（V2V，0–5 张本地 --ref）/ 延长（单段 3–10s）/ 串联（chain 仅支持 veo-lite）/ 超分（1080p|4k）
  gflow video edit "<视频路径或UUID>" "<编辑提示词>" --model omni-1.2 --resolution 720p --no-max-credits --project <project_id> --profile <profile> --out-dir "<项目目录>" --json
  gflow video extend "<原视频UUID或路径>" --prompt "<续写描述>" --duration 6 --no-max-credits --project <project_id> --profile <profile> --out-dir "<项目目录>" --json
  gflow video chain "<manifest.jsonl>" --model veo-lite --no-max-credits --profile <profile> --out-dir "<项目目录>" --json
  gflow video upscale "<视频UUID>" --scale 1080p --project <project_id> --profile <profile> --out "<项目目录>" --json
  ```
- **角色实体与拼场（可选，按主机可用性使用）**：`gflow character create/list` 与 `gflow scene create --out-file <路径>` 可在支持的账号上锁定跨镜头角色或服务端免费拼场；迁移到 `flow.google.com` 的账号若遇 `exit 36` / `exit 7`，直接回退到本地参考图 + FFmpeg 拼接，不强行重试。

### 4. 等待与缓存同步

- **长耗时等待**：视频或复杂生图常超 10 秒，转入后台任务后**不要轮询 `manage_task`**，结束本轮等待系统唤醒。
- **视频扣分后更新缓存**：视频成功后按实际扣分更新缓存（`omni-1.2` 720p 通常 3 分/秒，如 5s=15 分；不确定单价时用 `--refresh` 实测差值）；纯 `nano3` 生图不扣视频积分，无需 `--spend`。
  ```powershell
  python "%USERPROFILE%\.gemini\config\skills\gflow-flow-media\scripts\pick_profile.py" --spend <profile> 15
  ```

## 可选：Google Flow Music 网页端配乐（仅在明确需要 BGM/配乐时触发）

> **触发边界**：用户未要求配乐 / BGM / Flow Music / Lyria 时，**完全跳过本节**，不启动浏览器、不访问 `flowmusic.app`。

1. **走 `ego-browser` 网页端**：不安装第三方逆向音乐 CLI；按需读取 `ego-browser` Skill，在用户已登录的浏览器中打开 `https://www.flowmusic.app`（默认 Lyria 3.5）。
2. **提示词与纯音乐控稿**：按画面情绪、节奏（BPM）与乐器编排写提示词；做视频纯配乐时显式勾选/声明无歌词（`instrumental only, no vocals`）。
3. **产物强制落项目区 + C 盘零残留**：下载的无损 `.wav` 必须直接保存或**移动（非复制）**至当前项目区目录（如 `work/<集>/bgm/`），完成后确认系统 `Downloads` 与浏览器临时目录无残留副本，并及时关闭任务空间。
4. **音质核验与计费说明**：下载后用 `ffprobe` 校验时长/采样率，并做逐段 RMS/峰值能量检测（避开过长静音前奏或削波）；Flow Music 走独立音乐积分账本（实测约 5 分/首，含每日免费补给与 Plus 月度配额），**不扣 Flow 视频积分**，无需调用 `pick_profile.py --spend`。

## 成片质量与提示词防坑（实测铁律）

- **Veo/Omni 永远生成音频**：没有静音模式，不写声音也会脑补底噪；不需要原生音时在后期合成用 `-an` 剥离（或在混音时压低仅作环境氛围底噪）。
- **防黑边与胶片齿孔**：避免在提示词中写 `"35mm"` / `"IMAX"` / `"film grain"` 或以泛词 `"cinematic"` 开头导致出现黑边；显式正向写明 `"full-frame 9:16 image filling the entire frame edge to edge, no bars, no border"`（按实际画幅替换 `9:16`）。
- **防政策拒稿与乱码**：人物提示词**禁用敏感年龄数字/未成年人表述**（改用角色/体态/神态词）；画面中**禁止描述牌匾/旗帜/招牌/书页可读文字**（无字形锚点时 AI 必造乱码）。
- **防多镜头漂移与变形**：
  - 单次生成**最多 1 个人脸参考实体/肖像**（双人脸实体会报 HTTP 400），双人戏优先锁定主镜头人物，另一人用文字描述。
  - 同一场景的多机位必须先出 1 张锚点图 `t2i`，其余角度全部以 `i2i --ref <锚点>` 串联，不可多次独立 `t2i`。
  - 避免“光线自上而下移动 + 镜头上摇”等复合描述诱发主体缩放漂移；改写为明确的**光线状态**并声明主体全程保持位置与尺寸不变。
- **时序穿帮验收**：绝不凭单帧或 4 帧缩略图判合格——对成片镜头抽 **1fps 逐秒联排图（contact strip）**，逐秒核对 7 类时序问题：**物体缩放漂移、凭空出现/溶解、换脸、换装、背景畸变、多肢体/多人、越轴**。批量拍摄前先试拍 1 镜验证模板再继续。

## 常见错误码与维护速查

| 现象 / 退出码 | 原因 | 处理方式 |
|---|---|---|
| `exit 3` / 登录过期 | Cookie 过期 | 先跑 `gflow auth renew --profile <名>` 无头续期（无 `auth refresh` 命令）；续期失败再 `gflow auth login --profile <名> --browser chrome` |
| `exit 4` / `exit 6` | 429/503 限流 | 立即停手等待，**严禁循环重试** |
| `exit 7` / `exit 9` | 结果未知 / 排队超时 | **勿盲目重跑**！先 `gflow data media <id> --check -o json` 或去 Flow 项目核对是否已在渲染 |
| `exit 11` | 同号并发锁 / 参数配置错 | 检查是否同 `--profile` 双开，或检查 `--duration`/模型组合 |
| `exit 25` | Agent 编排器偏航 | 勿盲目重试，改写提示词并先核对项目里是否已生成 |
| `exit 36` | `flow.google.com` 迁移主机不支持该形态 | 不可重试；改传本地原图或同项目已编目 UUID，或改用本地 FFmpeg 拼接 |
| `exit 45` | 超出扣分上限 | 视频命令显式加 `--no-max-credits` 或调高 `--max-credits` |
| `exit 46` | 上传条款未同意 / 复制参考图被拒 | 优先改传原路径或同项目 UUID；若为首次条款（`next_action: consent`），请用户本人同意，**严禁代跑 `accept-upload-terms`** |
| `PUBLIC_ERROR_UNUSUAL_ACTIVITY` / reCAPTCHA 拒稿 | 反机器人风控 | 自动重试仍失败则停止并冷却 30–60 分钟；必要时设 `GFLOW_CLI_BROWSER_VISIBILITY=headed`（勿用已废弃的 `GFLOW_CLI_HEADLESS`） |

常用管理与升级命令：
- 账号与余额：`gflow auth list` / `gflow auth status --profile <名>` / `gflow auth renew --profile <名>` / `gflow auth use <名>` / `gflow credits list`
- 诊断与模型：`gflow doctor` / `gflow models` / `gflow capabilities --json`
- 升级 CLI（不覆写本 DIY Skill）：`gflow update --check` / `gflow update`
