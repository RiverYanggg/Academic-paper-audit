# 论文可信度核查 · Academic Paper Audit

面向科研投稿前自查的**多宿主 Agent 技能 + 确定性取证内核 + 本地 Web 审稿工作台**。  
Python 引擎负责 21 项可重复的程序取证（表格复算、伪随机曲线指纹、图像复用、书目多源核验、撤稿检索、隐藏提示注入等），AI Agent 独立通读全文、复核候选并补查遗漏，统一输出带**原文证据、PDF 坐标定位与覆盖缺口**的可审计报告。

**[开发与架构文档](docs/开发文档.md)**　·　[离线 HTML 汇报稿](docs/开发文档.html)　·　[技能入口](.agents/skills/academic-paper-audit/SKILL.md)　·　[多宿主适配说明](harnesses/README.md)　·　[评测说明](benchmark/README.md)

## 核心特性

- **双轨核查引擎**：21 项 PDF 确定性检查 + Agent 独立通读（`logic.agent`，共 22 个状态槽位）；单项失败、离线或未覆盖范围显式记为 `partial` / `skipped` / `error`，绝不将“未查到”静默算作“通过”。
- **四大 Agent 宿主原生适配**：以 `.agents/skills/academic-paper-audit/` 为唯一技能源，统一支持 **Codex (`codex`)**、**AntiGravity (`agy`)**、**Claude Code（免订阅直连 DeepSeek API）** 与 **DeepSeek Harness (`dsh`)**，同时保留零密钥的纯程序模式（`program_only`）。
- **产品化 Web 审稿工作台**：基于 FastAPI + 零构建 ES Module 前端，提供拖拽上传、基准快选、实时 SSE 进度与日志、左右分栏 PDF 红蓝框定位高亮、问题筛选与三态彩色处置标注、核查明细（盲区与数值验算底稿）、多会话「问问 AI」对话及 MD / JSON / HTML / 打印 PDF 导出。
- **开箱即安全**：所有 API 密钥仅通过环境变量或未跟踪的 `.local/.env` / `.env` 注入，接口响应与日志自动脱敏；CLI 扫描默认离线（需显式加 `--online`），Web 工作台默认开启联网书目核验且支持一键切换离线模式（联网核验仅发送书目元数据，从不外传论文全文）。

---

## 快速开始

先确保本机已安装 Git 与 [uv](https://docs.astral.sh/uv/)，克隆仓库后可按以下任一方式启动（推荐 Python 3.12，适用于 macOS / Linux）：

### 方式 A：让 AI Agent 帮你一键部署（推荐）

在仓库根目录打开 **Codex / AntiGravity / Claude Code / DeepSeek Harness** 任一客户端，直接粘贴下面这段提示词：

```text
请帮我部署并启动当前仓库（academic-paper-audit）的完整运行环境与 Web 审稿工作台：
1. 使用 `uv venv --python 3.12 .venv` 创建虚拟环境，并安装 `.agents/skills/academic-paper-audit/requirements.txt`、`requirements-web.txt` 和 `pytest`。
2. 运行 `.venv/bin/python -m harnesses probe` 检查本机可用宿主（Codex / AntiGravity / Claude Code / DeepSeek Harness）并向我汇报状态。
3. 运行 `PYTHONPATH=".agents/skills/academic-paper-audit/scripts:." .venv/bin/python -m pytest -q tests/test_contract.py tests/test_upgrade.py tests/test_harnesses.py tests/test_web_api.py` 确认环境与接口自检通过。
4. 启动 Web 工作台：`.venv/bin/python -m web --host 127.0.0.1 --port 8800`，然后告诉我访问地址 `http://127.0.0.1:8800`。
注意：不要把任何真实 API Key 写入 Git 跟踪文件；如需配置 DeepSeek API，提示我在终端 `export DEEPSEEK_API_KEY=...` 或写入未跟踪的 `.local/.env`。
```

### 方式 B：手动 3 步部署

```sh
# 1. 克隆并创建 Python 3.12 环境，安装取证核心与 Web 工作台依赖
git clone https://github.com/RiverYanggg/Academic-paper-audit.git
cd Academic-paper-audit
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r .agents/skills/academic-paper-audit/requirements.txt -r requirements-web.txt pytest

# 2. （可选）配置 DeepSeek API Key（环境变量或复制 .env.example 为 .local/.env）
cp .env.example .local/.env   # 按需填入 DEEPSEEK_API_KEY，.local/ 已列入 .gitignore
.venv/bin/python -m harnesses probe

# 3. 启动 Web 审稿工作台（或直接运行 CLI 演练）
.venv/bin/python -m web --host 127.0.0.1 --port 8800
```

### 开箱体验内置演示样例（`examples/`）

仓库自带 4 份原创、无版权风险的合成演示论文（无需自备测试 PDF，详见 [examples/README.md](examples/README.md)）：

- [`examples/01_fabricated_curves_and_citations.pdf`](examples/01_fabricated_curves_and_citations.pdf)：覆盖伪随机曲线指纹、双曲线共享噪声、假作者/错编号/虚构书目、表格均值/百分比算错与公式逻辑矛盾。
- [`examples/02_image_duplication_and_llm_residue.pdf`](examples/02_image_duplication_and_llm_residue.pdf)：覆盖跨图水平翻转图像复用、白底白字审稿提示注入、LLM 对话残留、未填占位符与悬空图表引用。
- [`examples/03_clean_control_paper.pdf`](examples/03_clean_control_paper.pdf)：干净对照组，验证零误报基线（0 BLOCKER / 0 HIGH / 0 MEDIUM / 0 LOW）。
- [`examples/04_citation_integrity_and_retraction.pdf`](examples/04_citation_integrity_and_retraction.pdf)：参考文献失实与撤稿引用专项演示（覆盖不存在的虚构文献、真题假作者/错年份、arXiv/DOI 编号错配、真实已撤稿文献与正文引用占位符）。

在 Web 工作台首页的 **一键体验典型样例** 卡片中可直接一键发起核查，或命令行运行：

```sh
S=.agents/skills/academic-paper-audit
.venv/bin/python "$S/scripts/scan.py" examples/01_fabricated_curves_and_citations.pdf out/demo01/signals.json --online --cache out/demo_cache.sqlite
.venv/bin/python "$S/scripts/export.py" examples/01_fabricated_curves_and_citations.pdf out/demo01/signals.json - out/demo01 --pages
```

**仅运行命令行演练（离线合成样例，无需模型密钥）：**

```sh
S=.agents/skills/academic-paper-audit
.venv/bin/python "$S/scripts/scan.py" tests/sample.pdf out/sample/signals.json
.venv/bin/python "$S/scripts/export.py" tests/sample.pdf out/sample/signals.json - out/sample --pages
```

**仅运行纯程序书目核验（需允许向学术库发送书目元数据）：**

```sh
# 可选：PAPER_AUDIT_HOME 指向存放 dblp.sqlite 的目录
.venv/bin/python "$S/scripts/scan.py" paper.pdf out/refs/signals.json --only citation --online --cache out/lookups.sqlite
.venv/bin/python "$S/scripts/export.py" paper.pdf out/refs/signals.json - out/refs
```

---

## 多 Harness 接入指南

项目以 `.agents/skills/academic-paper-audit/` 作为唯一技能源，通过 `harnesses/` 提供统一的探测与非交互运行接口（详见 [harnesses/README.md](harnesses/README.md)）：

| 宿主 ID | 运行时 | 技能发现机制 | 推荐模型与认证方式 |
|---|---|---|---|
| `codex` | OpenAI Codex CLI (`codex exec`) | 原生扫描 `.agents/skills/` | ChatGPT / OpenAI 登录（默认 `gpt-6.3-astra`） |
| `antigravity` | Google AntiGravity CLI (`agy -p`) | 原生扫描 `.agents/skills/` | AntiGravity CLI 登录（默认 `gemini-4-neon-high`） |
| `claude` | Claude Code CLI (`claude -p`) | `.claude/skills/academic-paper-audit` 相对软链接指向 `.agents/skills/academic-paper-audit` | **免订阅直连 DeepSeek Anthropic 接口**（`https://api.deepseek.com/anthropic`，默认 `deepseek-flash`），需 `$DEEPSEEK_API_KEY`；适配器自动加 `--setting-sources project,local` 并清洗继承环境变量，避免 `~/.claude/settings.json` 覆盖 |
| `deepseek` | DeepSeek Harness (`dsh headless --json`) | 原生扫描 `.agents/skills/` | DeepSeek 官方接口（默认 `deepseek-flash`，可选 `deepseek-v4-pro`），需 `$DEEPSEEK_API_KEY` |
| `program_only` | Python (`scan.py` + `export.py`) | 无需 Agent 宿主 | 21 项本地确定性程序检查，零 API 成本 |

```sh
# 探测本机宿主状态（不输出任何密钥明文或前缀）
.venv/bin/python -m harnesses probe

# 通过任意宿主运行单篇 PDF 完整核查（输出 report.json / live.json / locate.json / p*.jpg）
.venv/bin/python -m harnesses run --harness codex       --pdf paper.pdf --out out/run_codex  --online
.venv/bin/python -m harnesses run --harness antigravity --pdf paper.pdf --out out/run_agy    --online

export DEEPSEEK_API_KEY="your-deepseek-api-key-here"
.venv/bin/python -m harnesses run --harness claude      --pdf paper.pdf --out out/run_claude --online
.venv/bin/python -m harnesses run --harness deepseek    --pdf paper.pdf --out out/run_dsh    --online

# 纯程序离线扫描
.venv/bin/python -m harnesses run --harness program_only --pdf tests/sample.pdf --out out/run_prog
```

### 四宿主端到端实测成绩（双标杆论文）

在相同在线程序基线（`signals.json`）上，选取开发集紧凑论文 `P057`（7 页，4 项标注，含 2× KV Cache 推导、MLA 公式、流水线前后矛盾与 PCIe 带宽设置冲突）与植入错误综合论文 `P083`（11 页，7 项标注，覆盖数字、公式、前后矛盾、共享噪声曲线造假与假作者引用）进行 4 宿主端到端实测，合计命中 **43/44（97.7%）**：

| 宿主 | 模型 | `P057`（4 GT） | `P083`（7 GT） | 合计 GT 召回 | 定位高亮率 |
|---|---|---:|---:|---:|---:|
| *仅程序基线 (`program_only`)* | *无 LLM* | *0/4* | *3/7* | *3/11 (27.3%)* | *—* |
| **Codex** (`codex`) | `gpt-6.3-astra` | **4/4 (100%)** | **7/7 (100%)** | **11/11 (100%)** | 40/40 (100%) |
| **AntiGravity** (`antigravity`) | `gemini-4-neon-high` | **4/4 (100%)** | **7/7 (100%)** | **11/11 (100%)** | 24/24 (100%) |
| **Claude Code** (`claude`) | `deepseek-flash` (DeepSeek API) | **4/4 (100%)** | **6/7 (85.7%)** | **10/11 (90.9%)** | 29/35 (82.9%) |
| **DeepSeek Harness** (`deepseek`) | `deepseek-flash` | **4/4 (100%)** | **7/7 (100%)** | **11/11 (100%)** | 25/25 (100%) |

---

## Web 审稿工作台使用指南

启动 `.venv/bin/python -m web --host 127.0.0.1 --port 8800`（可选 `--data .local/web_data`、`--workers 2`）并访问 `http://127.0.0.1:8800`：

- **工作台总览 (`#/`)**：展示任务总数、运行中任务、高风险/需修正数量与宿主状态栏；顶部状态浮窗实时显示四大宿主、DBLP 索引、撤稿库与本地 OCR 就绪情况（绝不暴露密钥）。
- **新建核查 (`#/new`)**：支持 **PDF 拖拽上传**（扫描件友好提示，不强行阻断）与 **样例/基准快选**（既可发起全新核查，也可秒级导入已有预计算或历史宿主导出结果）；可自由选择 `完整核查 / 仅程序扫描 / 仅引用核验`、四大宿主与模型，联网书目核验默认开启并可随时切回离线。
- **实时任务流与容错**：通过 SSE 实时推送页面渲染、程序扫描、Agent 审读与导出阶段进度、逐项检查状态与实时日志；支持随时取消、切换宿主重试，以及 Agent 阶段失败时一键回退导出程序扫描结果。
- **左右分栏 PDF 对照 (`#/jobs/:id`)**：
  - 左侧 PDF 阅读器支持缩放、跳页、键盘导航（`j`/`k`/`←`/`→`/`Esc`）、逐页问题密度条，点击问题自动跳转并以红/蓝/图框高亮 `原文`、`对照` 或对应图表区域。
  - 右侧分为三大清晰区域：**问题清单**（按严重度/确定性/需修正/类别/处置状态多维筛选，支持持久化标记 `待处理 / 已解决 / 忽略误报` 及备注，不同状态卡片直观变色区分）、**核查明细**（集中呈现 `需人工补查的盲区`、`数值验算底稿` 与 22 项检查状态留档）、**问问 AI**（支持 `+ 新对话` 与多会话历史切换，围绕当前问题或页码发起上下文问答，回复中的 `p.N` 可直接点击跳页）。
- **多格式导出与安全**：一键下载 **Markdown**、**结构化 JSON**、**离线 HTML** 报告，或打开 `#/jobs/:id/print` 打印导出 PDF；后端启用严格 CSP（`script-src 'self'`）与 `Cache-Control: no-store`，仅监听本机回环地址。

---

## 历史 132 篇基准评测快照

| 口径 | 已知问题检出 | 解释 |
|---|---:|---|
| 分组最新 | **235/279 · 84.23%** | 7 篇重新通读、10 篇纯程序核验、115 篇沿用 |
| 全部按 Agent 通读结果 | 226/279 · 81.00% | 专项保留 Agent 通读的 31/40 |
| 假引用专项 | 40/40 | 只查书目，切出 460/464 条，另有 8 条中高等级额外提醒 |
| 植入错误 | 75/75 | 定向重审命中 48/48，沿用其余 27 处 |

排除假引用专项，其余 122 篇通读的可判定提醒中有 9/1,554（0.58%）为误读或无须处理，另有 84 条无法判断。完整指标见[开发文档](docs/开发文档.md)、[匿名汇总](docs/metrics.json)与[评测说明](benchmark/README.md)。

---

## 项目目录结构

| 目录 / 文件 | 说明 |
|---|---|
| `.agents/skills/academic-paper-audit/` | 可独立分发的原生技能、依赖、Schema（`review.schema.json`）、取证脚本与内置数据 |
| `.claude/skills/academic-paper-audit` | 指向 `.agents/skills/academic-paper-audit` 的相对软链接，供 Claude Code 原生发现 |
| `harnesses/` | 多宿主统一探测、非交互运行、超时恢复与追问适配层（`adapters.py`, `__main__.py`, `README.md`） |
| `web/` 与 `requirements-web.txt` | 本地 Web 审稿工作台（FastAPI REST/SSE 后端、SQLite 台账、多格式导出与零构建 SPA 前端） |
| `.env.example` | 可选环境变量模板（仅占位符，使用前复制到未跟踪的 `.local/.env` 或 `.env`） |
| `examples/` | 4 份开箱即用的原创合成演示论文（曲线造假/假引用、图像复用/隐藏注入、干净对照、参考文献失实与撤稿专项）及生成脚本与对照清单 |
| `docs/` | 离线 HTML 汇报稿、Markdown 开发与架构文档、基准汇总快照（`metrics.json`） |
| `tools/` | 文档构建（`build_docs.py`）、指标汇总（`metrics.py`）与独立技能包打包（`package.py`） |
| `tests/` | 合成 PDF、旧版输入样例，以及核心契约、PRNG、多宿主与 Web API 自动化测试 |
| `benchmark/` | 公开评测脚本与提示词；论文原件、标注答案、缓存、日志及逐篇报告仅保留在本地 |

## 测试与打包发布

```sh
S=.agents/skills/academic-paper-audit

# 快速回归测试（契约、升级逻辑、多宿主适配与 Web API）
PYTHONPATH="$S/scripts:." .venv/bin/python -m pytest -q tests/test_contract.py tests/test_upgrade.py tests/test_harnesses.py tests/test_web_api.py

# 全量测试（含 PRNG 曲线搜索测试，耗时约 1-2 分钟）
PYTHONPATH="$S/scripts:." .venv/bin/python -m pytest -q tests

# 重新构建离线 HTML 文档（需要 Pandoc）与独立技能 ZIP 包
.venv/bin/python tools/build_docs.py
.venv/bin/python tools/package.py
```

安装包 `academic-paper-audit.zip` 为本地生成产物，只包含 `.agents/skills/academic-paper-audit/`（41 个文件），不会混入 `web/`、`harnesses/` 或本地评测数据。安装到其他项目时在目标仓库根目录解压并保留隐藏目录 `.agents`（若使用 Claude Code，建议同时保留或建立 `.claude/skills/academic-paper-audit` 软链接）。

## 文档导航

- **[docs/开发文档.md](docs/开发文档.md)** / **[docs/开发文档.html](docs/开发文档.html)**：系统架构、端到端数据流、21 项检测原理、数据契约与评测详情（HTML 支持离线演示与打印汇报）。
- **[harnesses/README.md](harnesses/README.md)**：Codex / AntiGravity / Claude Code (DeepSeek API) / DeepSeek Harness (`dsh`) 的命令行用法与安全隔离细节。
- **[.agents/skills/academic-paper-audit/SKILL.md](.agents/skills/academic-paper-audit/SKILL.md)**：Agent 通读原则、派生量复算标准与覆盖缺口要求。
- **[benchmark/README.md](benchmark/README.md)**：132 篇论文分组评测设计与本地复现方法。

---

检查模块移植自 Preflight，沿用 [AGPL-3.0-only](LICENSE)。数据及第三方依赖按各自使用条件管理。
