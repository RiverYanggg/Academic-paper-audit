# 论文可信度核查 · Academic Paper Audit

用于投稿前检查论文 PDF 的原生 Codex Skill。Python 负责可重复的程序检查，Agent 独立审读原文、复核候选并补查遗漏。可以仅用 Python 查书目，无须配置模型密钥。

**[开发文档](docs/开发文档.md)**　·　[离线 HTML（下载后打开）](docs/开发文档.html)　·　[技能入口](.agents/skills/academic-paper-audit/SKILL.md)　·　[评测说明](benchmark/README.md)

## 快速开始

先安装 Git 和 [uv](https://docs.astral.sh/uv/)，然后克隆仓库并运行合成样例。以下命令适用于 macOS 和 Linux，建议使用 Python 3.12。命令中的 `S` 指向可单独安装的技能目录。

```sh
git clone https://github.com/RiverYanggg/Academic-paper-audit.git
cd Academic-paper-audit
S=.agents/skills/academic-paper-audit
uv venv --python 3.12
uv pip install -r "$S/requirements.txt" pytest
source .venv/bin/activate
python "$S/scripts/scan.py" tests/sample.pdf out/signals.json
python "$S/scripts/export.py" tests/sample.pdf out/signals.json - out --pages
```

查看 `out/report.json` 的各项状态、证据和覆盖范围。演练使用合成样例，默认离线。正式使用时替换 PDF，为每篇文稿分配独立的输出目录。

**通读模式**　在项目中打开 Codex，输入“用 $academic-paper-audit 审核 paper.pdf，先独立阅读，再复核程序候选，按 review.schema.json 保存通读结果，列出未完成的检查”。可在授权范围内自由选用工具。当前只实测了 Codex。

**纯程序书目模式**　确认允许向学术库发送书目元数据后，再运行以下命令。可用 `PAPER_AUDIT_HOME` 指定存放 `dblp.sqlite` 的目录。索引与缓存不随包分发。

```sh
python "$S/scripts/scan.py" paper.pdf out/refs/signals.json --only citation --online --cache out/lookups.sqlite
python "$S/scripts/export.py" paper.pdf out/refs/signals.json - out/refs
```

## 最终评测快照

| 口径 | 已知问题检出 | 解释 |
|---|---:|---|
| 分组最新 | **235/279 · 84.23%** | 7 篇重新通读、10 篇纯程序核验、115 篇沿用 |
| 全部按 Agent 通读结果 | 226/279 · 81.00% | 专项保留 Agent 通读的 31/40 |
| 假引用专项 | 40/40 | 只查书目，切出 460/464 条，另有 8 条中高等级额外提醒 |
| 植入错误 | 75/75 | 定向重审命中 48/48，沿用其余 27 处 |

定向复测使用已见过的样本。排除假引用专项，其余 122 篇通读的可判定提醒中有 9/1,554（0.58%）为误读或无须处理，另有 84 条无法判断。详见[开发文档](docs/开发文档.md)和[匿名汇总](docs/metrics.json)。[分组结果与复测方法](benchmark/README.md)列出了公开材料和本地实验数据的范围。

## 仓库结构

| 目录 | 内容 |
|---|---|
| `.agents/skills/academic-paper-audit/` | 可分发的技能、依赖、数据契约、程序与内置资源 |
| `docs/` | 离线 HTML、Markdown 与汇总快照 |
| `tools/` | 文档构建、指标汇总与安装包生成 |
| `tests/` | 合成 PDF、旧版输入样例、回归测试 |
| `benchmark/` | 评测工具和提示词。论文、答案、缓存、日志及逐篇报告仅保留在本地 |

## 开发与发布

```sh
PYTHONPATH="$S/scripts" python -m pytest -q tests
python tools/build_docs.py
python tools/package.py
```

文档构建需要 Pandoc。安装包 `academic-paper-audit.zip` 为本地产物，只包含技能目录。安装时在目标项目根目录解压，确保保留隐藏目录 `.agents`。不要把整个评测项目复制到单篇审稿工作区。

产品后端可读取导出的报告、提醒、定位和最终进度。实时进度、身份验证与审批台账仍由接入方实现。检查模块移植自 Preflight，沿用 [AGPL-3.0-only](LICENSE)。数据及第三方依赖按各自使用条件管理。
