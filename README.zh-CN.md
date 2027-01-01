<p align="center">
  <img alt="Preflight：投稿前，先给论文做一次起飞检查。地勤人员正在检查一架用论文折成的巨大纸飞机：有人圈出算错的均值，有人用放大镜对照两条过于相似的曲线，有人标出加起来等于 106% 的一行。" src="docs/assets/banner.webp" width="100%">
</p>

<p align="center"><b>投稿前，先给论文做一次起飞检查。</b></p>

<p align="center">
  <a href="README.md">English</a> ·
  <b>简体中文</b> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="docs/checks.md">检查项</a> ·
  <a href="#评测">评测</a> ·
  <a href="docs/architecture.md">架构</a>
</p>

<p align="center">
  <a href="https://github.com/RiverYanggg/Preflight/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/RiverYanggg/Preflight/actions/workflows/ci.yml/badge.svg?branch=main"></a>
  <a href="pyproject.toml"><img alt="Python 3.11、3.12" src="https://img.shields.io/badge/python-3.11%20%7C%203.12-0B6B4F"></a>
  <a href="LICENSE"><img alt="AGPL-3.0 许可" src="https://img.shields.io/badge/license-AGPL--3.0-0B6B4F"></a>
  <a href="CONTRIBUTING.md"><img alt="欢迎 PR" src="https://img.shields.io/badge/PRs-welcome-0B6B4F"></a>
</p>

Preflight 像一位细心的审稿人那样读论文。给它一份 PDF，它会重算表格、核对参考文献、检查图片，再通读全文找出前后矛盾。每个问题都能点回论文里的原处。

<p align="center">
  <img alt="拖入论文，纸飞机起飞，清单逐项完成，点击问题跳到原文，就其中一条向 AI 提问，最后签字导出报告" src="docs/assets/demo-zh.webp" width="100%">
  <br><sub>示例论文为合成内容，等待过程已加速。</sub>
</p>

## 能抓到什么

<p align="center">
  <a href="docs/checks.md#tables-and-statistics"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/findings/average-zh-dark.webp"><img alt="均值算错：写的是 86.4，应为 81.6" src="docs/assets/findings/average-zh-light.webp" width="405"></picture></a>
  <a href="docs/checks.md#curves"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/findings/seed-zh-dark.webp"><img alt="训练曲线的噪声与 NumPy 种子 42 吻合，r = 0.999996" src="docs/assets/findings/seed-zh-light.webp" width="405"></picture></a>
  <a href="docs/checks.md#images"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/findings/mirror-zh-dark.webp"><img alt="两个样本其实是同一张图的镜像" src="docs/assets/findings/mirror-zh-light.webp" width="405"></picture></a>
  <a href="docs/checks.md#text"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/findings/hidden-zh-dark.webp"><img alt="白纸上的白字，要求 AI 审稿人给好评" src="docs/assets/findings/hidden-zh-light.webp" width="405"></picture></a>
  <a href="docs/checks.md#references"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/findings/reference-zh-dark.webp"><img alt="编造的参考文献，用了 ResNet 的 arXiv 编号" src="docs/assets/findings/reference-zh-light.webp" width="405"></picture></a>
  <a href="docs/checks.md"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/findings/speedup-zh-dark.webp"><img alt="摘要称 3.2 倍，正文只有 1.84 倍" src="docs/assets/findings/speedup-zh-light.webp" width="405"></picture></a>
</p>

这 6 个都是 Preflight 在本仓库[示例论文](examples/README.md)里实际找到的问题，论文是合成的，错误是预先埋好的。

## 特点

- **检查整篇论文，不只是参考文献。** 数字、公式、表格、插图、曲线、引用、隐藏文字，以及互相矛盾的说法。
- **程序和 AI 配合。** 21 项程序检查给出可以重算的证据；AI 再通读全文，复核这些线索，并寻找程序看不到的问题。
- **每个问题都有出处。** 点开问题，PDF 会跳到对应的句子、单元格或图片。
- **没查就是没查。** 跳过、离线或没有完成的检查会如实列出，不会显示为通过。
- **可以签字的报告。** 把问题标为已处理或误报，写上备注，签字后导出 PDF 或 HTML。
- **在自己的电脑上运行。** 用你已有的 AI 工具：Codex、AntiGravity、Claude Code 或 DeepSeek。没有 AI 时，程序检查也能单独运行。

## 快速开始

需要 macOS 或 Linux，并安装 [Git](https://git-scm.com) 和 [uv](https://docs.astral.sh/uv/)。

```sh
git clone https://github.com/RiverYanggg/Preflight.git
cd Preflight
uv run preflight dblp   # 只需一次：安装最新的 DBLP 索引，用来核对参考文献
uv run preflight
```

有了 DBLP 索引，大多数计算机类文献在本地几毫秒就能查到。安装时下载 1.1 GB，装好后占 3.3 GB，通常要半小时以上。也可以跳过，以后再装：那样参考文献只能联网查，会慢一些，多数出处和年份也核对不了。每隔几个月再运行一次这条命令，就会更新到最新版。

打开 <http://127.0.0.1:8800>，拖入 PDF。手边没有论文时，可以用 [4 篇示例论文](examples/README.md)，里面预先埋了错误。

### 选择引擎

Preflight 会自动找到本机已安装的引擎。全文核查需要其中任意一个，参考文献核查不需要。

| 引擎 | 准备 |
|---|---|
| [Codex](https://github.com/openai/codex)（测试最充分） | 运行 `codex login` 登录 |
| AntiGravity | 运行 `agy login` 登录 |
| Claude Code | 登录，或设置 `DEEPSEEK_API_KEY` 改用 DeepSeek 模型 |
| DeepSeek Harness | 设置 `DEEPSEEK_API_KEY` |

`uv run preflight probe` 会列出找到的引擎。密钥可以写在 `.local/.env`，Git 不会跟踪这个文件，格式见 [.env.example](.env.example)。

### 不打开网页也能用

```sh
uv run preflight run --harness codex --pdf paper.pdf --out out/paper --online
uv run preflight run --harness program_only --pdf paper.pdf --out out/paper   # 不用 AI，不联网
```

这些检查同时是一个标准的 [Agent 技能](.agents/skills/academic-paper-audit/SKILL.md)。用 Codex、AntiGravity 或 Claude Code 打开本仓库，让它核查一份 PDF 即可。

## 查什么

| 方面 | 例子 |
|---|---|
| **参考文献** | 不存在的论文、写错的作者或编号、已撤稿的文献、占位条目 |
| **表格与统计** | 均值和各行对不上、比例之和不是 100%、不可能的 p 值、最优值加粗错误 |
| **曲线** | 和固定种子的随机序列吻合、两次“独立”实验的噪声相同 |
| **图片** | 裁剪、镜像或旋转后重复使用，图中文字乱码 |
| **正文** | 残留的 AI 对话、写给审稿人的隐藏指令、没填的占位符、引用了不存在的图表 |
| **论证**（AI） | 摘要和结果不一致、公式和文字描述不一致、结论超出证据 |

每项检查的原理和可能出错的情况见 [docs/checks.md](docs/checks.md)（英文）。

## 评测

132 篇论文里有 253 个只看 PDF 就能判断的已知问题，Preflight 找到 **247 个（97.6%）**。

<p align="center">
  <picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/benchmark-zh-dark.webp"><img alt="各类问题的检出数：数字 54/54，引用 51/51，前后矛盾 40/40，公式 37/37，图中细节 21/25，结论与论断 19/21，曲线造假 13/13，实验设置 7/7，重复图片 5/5" src="docs/assets/benchmark-zh-light.webp" width="100%"></picture>
</p>

<details>
<summary>用表格查看</summary>

| 问题类型 | 找到 | | 问题类型 | 找到 |
|---|---:|---|---|---:|
| 数字 | 54 / 54 | | 曲线造假 | 13 / 13 |
| 引用 | 51 / 51 | | 实验设置 | 7 / 7 |
| 前后矛盾 | 40 / 40 | | 重复图片 | 5 / 5 |
| 公式 | 37 / 37 | | 结论与论断 | 19 / 21 |
| | | | **图** | **21 / 25** |

</details>

其中 59 篇留出集论文找到 76/80，可判定的提醒里有 1.7% 是错的。

**请谨慎看待这些数字。** 它们来自 Codex 对每篇论文通读两遍的结果，留出集只这样完整跑过一次。判分由模型按书面规则完成，253 条里有 115 条沿用上一版的结果，论文原件也没有公开。目前最弱的是看图中细节。方法、对比和全部局限见 [benchmark/README.md](benchmark/README.md)（英文）。

## 工作流程

<p align="center">
  <picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/flow-zh-dark.webp"><img alt="PDF，21 项程序检查，AI 通读全文，第二遍只查漏，问题对应到原文，处理并签字" src="docs/assets/flow-zh-light.webp" width="100%"></picture>
</p>

第二遍查漏目前只在使用 Codex 时进行。某一步失败时，结果会如实说明，并保留已经找到的问题。详见 [docs/architecture.md](docs/architecture.md)（英文）。

## 隐私

- 应用只监听 `127.0.0.1`，论文、结果和签字都保存在你的硬盘上。
- 全文核查会把论文交给你选择的 AI 引擎，适用该服务商的条款。
- 核对参考文献时，只向公开学术数据库发送题名、作者和编号，不会发送论文本身。全文核查时，这些库都查不到的条目还会交给本机 AI 引擎上网搜索，同样只发这一条；设 `PREFLIGHT_WEB_SEARCH=0` 可关闭。

对 AI 来说，PDF 是不可信的输入。把 Preflight 开放给别人使用前，请先读 [SECURITY.md](SECURITY.md)；要在服务器上运行并管理账号和配额，见 [docs/deployment.md](docs/deployment.md)。

> [!IMPORTANT]
> 每个问题都只是线索，不是对作者的定论。使用前请对照原文核实。

## 参与贡献

最有用的反馈是误报和漏检，欢迎[提交 issue](https://github.com/RiverYanggg/Preflight/issues/new/choose)，中英文都可以。想改代码，请从 [CONTRIBUTING.md](CONTRIBUTING.md) 开始。

## 致谢

检查模块移植自 Preflight 0.4.2。参考文献数据来自 Crossref、arXiv、OpenReview、OpenAlex、Semantic Scholar 和 Hugging Face，也可以使用本地的 DBLP 索引。本项目与参考文献检查工具 [paper-preflight](https://github.com/Fanglei-Liu/paper-preflight) 没有关联；如果你用 LaTeX 或 Word 写论文，推荐也试试它。

## 许可

[AGPL-3.0](LICENSE)。如果你把修改后的版本作为服务提供，需要向用户公开源代码。
