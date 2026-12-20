# TLDR Daily Podcast

全链路 **0 元成本**、全自动云端运行的个人专属每日科技播客流水线。  
每天早上 05:17（北京时间，避开整点队列高峰，确保 07:00 通勤前就绪）自动拉取你 Gmail 中的 TLDR 系列邮件，剔除赞助商广告、按你的个人兴趣精选核心资讯，生成地道口语双人对谈播客（支持中文/英文），输出 `-16 LUFS` 响度标准化 MP3 与标准 Podcast RSS 2.0 Feed，让你通勤路上用手机播客 App 随时收听。

---

## 核心特性

- **全链路零成本**：
  - 文本筛选 + 口语剧本：Google Gemini 免费层（`gemini-3.8-flash`）。
  - 主语音引擎：`gemini-3.8-flash-tts`（原生多说话人双人对谈与语气控制，按话题边界安全分段合成）。
  - 备用语音引擎：`edge-tts`（完全免费、无额度限制；当 Gemini 配额超限时自动**整集平滑降级**，避免单集内音色突变）。
  - 云端调度与托管：GitHub Actions + GitHub Pages / Cloudflare Pages。
- **精准广告清洗**：自动剔除 `(Sponsor)`、`Together with` 赞助商区块、追踪像素与页脚退订内容，并自动解包 TLDR 跳转追踪链接。
- **地道双人对谈剧本**：支持 `--lang zh`（《硅谷101》/《声动早咖啡》风格，专业术语自然保留英文）和 `--lang en`（美式科技播客对谈风），严禁念出 URL、严禁播音汇报腔，同时自动生成带原文链接的 Show Notes。
- **标准 Podcast RSS + 隐私保护 + 防爆仓**：
  - 兼容 Apple Podcasts / Pocket Casts / AntennaPod。
  - 支持 `FEED_FILENAME=feed-<随机串>.xml` + `robots.txt` + `<itunes:block>yes</itunes:block>` 防止个人订阅被公开索引。
  - 每次自动保留最近 **21 天** MP3 并清理过期音频，免费空间永不爆仓。

---

## 保姆级部署指南（10 分钟上线）

### 第 1 步：获取 Google Gemini 免费 API Key

1. 打开 [Google AI Studio](https://aistudio.google.com/apikey) 并使用 Google 账号登录。
2. 点击 **Create API key**，复制生成的密钥（保存备用，后续填为 `GEMINI_API_KEY`）。
3. 本项目文本生成与主 TTS 均共用这一个免费 Key，无需绑定信用卡。

---

### 第 2 步：开启 Gmail IMAP 并生成 16 位应用专用密码

> **安全提示**：严禁使用 Gmail 主密码，也严禁将密码提交到任何代码文件中。

1. 打开 Gmail 网页版 → 右上角齿轮 **查看所有设置** → **转发和 POP/IMAP** → 确认已启用 **IMAP** 并保存。
2. 访问 [Google 账号安全设置](https://myaccount.google.com/security)，确保已开启 **两步验证（2-Step Verification）**。
3. 在顶部搜索框搜索 **应用专用密码（App passwords）**（或直接访问 `https://myaccount.google.com/apppasswords`）。
4. 应用名称填 `TLDR Podcast`，点击 **创建**。
5. 复制弹出的 **16 位密码**（去掉中间空格，例如 `abcd efgh ijkl mnop` → `abcdefghijklmnop`），保存备用（后续填为 `GMAIL_APP_PASSWORD`）。

---

### 第 3 步：推送代码到 GitHub 并配置 Secrets

1. 在 GitHub 创建一个新仓库（建议设为 **Private 私有仓库** 保护个人配置；若使用 GitHub Pages 免费版托管则需 Public，**若想代码私有且免费托管，推荐第 4 步的方案 B：Cloudflare Pages**）。
2. 将本项目推送到你的 GitHub 仓库 `main` 分支。
3. 打开仓库 **Settings → Secrets and variables → Actions → Secrets**，点击 **New repository secret**，依次添加以下 5 个 Secret：

| Secret 名称 | 必填 | 示例值 / 说明 |
| :--- | :---: | :--- |
| `GMAIL_USER` | 是 | `yourname@gmail.com` |
| `GMAIL_APP_PASSWORD` | 是 | 第 2 步生成的 16 位应用专用密码（无空格） |
| `GEMINI_API_KEY` | 是 | 第 1 步申请的 Gemini API Key |
| `FEED_FILENAME` | 推荐 | 带随机后缀的隐私文件名，如 `feed-7f9a2c4e.xml`（不填默认为 `feed.xml`） |
| `PODCAST_BASE_URL` | 是 | 你的托管站点根地址（**末尾不要加 `/`**）：<br>• GitHub Pages：`https://<用户名>.github.io/<仓库名>`<br>• Cloudflare Pages：`https://<项目名>.pages.dev` |

> 可选：你也可以在 **Variables** 标签页按需覆盖 `AUDIO_BITRATE`（默认 `64k`）、`AUDIO_CHANNELS`（默认 `1` 单声道）、`RETENTION_DAYS`（默认 `21`）、`PODCAST_TITLE` 等非敏感参数。

---

### 第 4 步：配置零成本静态托管（二选一）

> **隐私保护重要提示**：如果你希望 RSS 链接和音频真正仅限自己收听，**强烈建议选择方案 B（Private 私有仓库 + Cloudflare Pages）**。方案 A 的免费版 GitHub Pages 要求仓库为 Public，公开仓库下任何人都可以在 GitHub 网页直接浏览 `gh-pages` 分支的文件名（即使加了随机后缀）。
>
> **60 天保活提示**：GitHub Actions 会在仓库连续 **60 天无新 commit** 时自动暂停定时任务（`schedule`）。若长时间未修改代码，记得每隔 1~2 个月在 Actions 页面点击一次 **Enable workflow** 或微调一次 `config/interests.yaml`。

#### 方案 A：GitHub Pages（最简单，无需额外账号）

1. 先去仓库 **Actions → Daily TLDR Podcast → Run workflow** 手动触发一次，等待运行完成自动生成 `gh-pages` 分支。
2. 打开仓库 **Settings → Pages**：
   - **Source** 选择 `Deploy from a branch`
   - **Branch** 选择 `gh-pages`、目录选 `/ (root)`，点击 **Save**。
3. 1~2 分钟后，你的播客订阅地址即生效：
   ```text
   https://<你的GitHub用户名>.github.io/<你的仓库名>/<你的FEED_FILENAME>
   ```

#### 方案 B：Cloudflare Pages（推荐：支持 Private 私有仓库 + 全球高速 CDN）

1. 先在 GitHub Actions 手动运行一次 `Daily TLDR Podcast` 生成 `gh-pages` 分支。
2. 登录 [Cloudflare Dashboard](https://dash.cloudflare.com/) → 左侧 **Workers & Pages** → **Create** → **Pages** → **Connect to Git**。
3. 授权并选中你的 GitHub 仓库，按如下配置：
   - **Production branch**：选择 `gh-pages`（关键！）
   - **Build command**：留空
   - **Build output directory**：填 `/`（或留空）
4. 点击 **Save and Deploy**。部署完成后，把 Cloudflare 分配的 `https://<项目名>.pages.dev` 填回 GitHub Secrets 的 `PODCAST_BASE_URL`（并再手动触发一次 Workflow 刷新 RSS 中的音频链接）。
5. 你的播客订阅地址即：
   ```text
   https://<项目名>.pages.dev/<你的FEED_FILENAME>
   ```

---

### 第 5 步：在手机播客 App 添加订阅

复制你的 RSS 订阅链接（例如 `https://my-tldr.pages.dev/feed-7f9a2c4e.xml`）：

- **Apple Podcasts（iOS / macOS）**：打开「资料库（Library）」→ 右上角 `...` → **通过 URL 关注节目（Follow a Show by URL）** → 粘贴链接 → 关注。
- **Pocket Casts（iOS / Android）**：打开「发现（Discover）」→ 顶部搜索栏直接粘贴完整 RSS URL → 回车 → 点击 **Subscribe**。
- **AntennaPod（Android 开源免费）**：点击底部 **+ 添加播客** → **通过 RSS 地址添加** → 粘贴链接 → 确认。

订阅成功后，每期节目都会显示封面、标题，点进单集详情即可直接点击 Show Notes 里的原文链接！

---

## 本地调试与口语风格调教

### 1. 安装本地依赖

需要 Python 3.11+ 与系统 `ffmpeg`：

```bash
# 创建虚拟环境并安装依赖
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

pip install -r requirements.txt
cp .env.example .env
# 编辑 .env 填入 GEMINI_API_KEY 等变量
```

### 2. `--dry-run` 快速调教口语风格（不消耗 TTS 额度）

使用内置的模拟 TLDR 邮件，无需配置 Gmail 即可直接测试清洗、筛选和口语剧本质量：

```bash
# 中文口语剧本调试
python -m src.main --mock-emails --lang zh --dry-run

# 英文口语剧本调试
python -m src.main --mock-emails --lang en --dry-run
```

脚本会直接打印在终端，并保存至 `output/dry_run/`（含 `.json` 和 `.md`）。你可以反复调整 `config/interests.yaml`（兴趣权重、屏蔽词、主播设定）或 `src/editorial/prompts.py` 直到对谈风格完全合你胃口。

### 3. 直接用样板剧本测试 TTS 与 `-16 LUFS` 音频后期

```bash
# 用免费无限制的 Edge-TTS 测试端到端语音合成 + RSS 生成
python -m src.main --from-script tests/fixtures/sample_script.json --tts edge

# 用 Gemini 3.8 Flash TTS（或 auto 自动降级）测试
python -m src.main --from-script tests/fixtures/sample_script.json --tts auto
```

### 4. 运行单元测试

```bash
pytest -v tests/
```

---

## 个性化定制

- **调整关注领域与屏蔽词**：编辑 `config/interests.yaml` 中的 `topics`（1~10 分权重）、`boost_keywords`、`block_keywords` 及 `hosts` 主播人设与音色。
- **替换播客封面**：将你喜欢的正方形图片（建议 1400×1400 JPG）覆盖 `assets/cover.jpg` 提交即可自动同步到 RSS。
- **周末无邮件行为**：TLDR 邮件通常仅工作日发送，周末定时任务检测到近 24 小时无新邮件时会优雅退出（Exit 0），不会报错也不会影响已有 RSS。
