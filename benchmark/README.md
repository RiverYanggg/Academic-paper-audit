# 针对性复测

打开「评审对比.html」查看汇总。初始 132 份匿名 PDF 按 keys/labels/pdf_sha256.txt 校验。baseline 为裸 Codex 冻结结果。keys 只用于校验与计分。报告首表按最新组别来源汇总，附录按通读结果比较。两种口径不能当作同一次全新盲测。

- 假引用 10 篇从 blind 目录读取论文，在两个独立 Python 进程中使用完整 citation 系列检查、DBLP 和公开书目元数据缓存，不用 LLM、Agent 或目标条目。缓存只保存公开查询响应，未读取旧命中表。fullrefs 为扫描输出，web-refs 为单独产品导出，logic.agent 保留 skipped。tools/score_refs.py 运行在扫描之后，按 PDF 哈希、题名、作者、异常类型及 MEDIUM 以上等级核对 40 个标注。真作者配假题名接受 missing 或 altered，错误编号需有编号错配证据。切分缺失单列。额外提醒按未改动条目位置统计，不能一律视为误报。
- 植入组只重新通读 rerun.txt 所列 7 篇。沿用上次非书目程序信号，重新运行 3 项书目检查。每篇使用一份全新的临时目录，只提供匿名 PDF、页面文本与图、技能和同篇程序信号。开启公开书目补查。Codex CLI medium 阅读，随后不同会话按 grade.txt 和 verify.txt 独立匹配和复核。全篇采用新输出，不选两轮表现更好者。剩余 4 篇沿用。原论文有 75 条标注。
- 通读附录和 web 目录保留 132 份 Agent 结果，其中 125 篇沿用，包括未重新通读的 10 篇专项。此前书目查询使用约 125 秒远端启动预算，此次 17 篇全部取消。独立误报复核只用论文和提醒，数据库信息可能无法验证。完整日志含论文内容，仅供本地使用。
- results 中的序号按 issues 从 1 开始计。grading 对应判分和独立复核。web 中 report 为结束时报告，进度和提醒为最终快照。validate.py 是可选的旧版读取兼容测试，运行时需要旧产品源码。常规使用和重建结果不需要旧项目。

## 复现

从项目根目录激活 Python 环境，进入 benchmark。仅重建汇总时执行 python tools/compare.py，无需联网。若仅复跑假引用，另建干净的私有副本，保留 blind、keys、tools、父级 .agents 与空 logs 目录，设置 PAPER_AUDIT_HOME 指向独立的 DBLP 和 HTTP 缓存目录，执行以下两步。仅首步联网。

    python tools/refs.py P074 P054 P005 P071 P008 P081 P128 P004 P033 P082
    python tools/score_refs.py

重做本次全部定向实验时，在独立副本保留其余所有论文结果和 local，将 fullrefs 与 web-refs 换成空目录，仅移走 rerun.txt 所列论文对应的 results 和 grading 文件。程序会跳过已有输出。以下第 2、3 步需要已登录 Codex，并使用其配额。

    python tools/refs.py $(cat subset.txt)
    python tools/pipeline.py 5 once
    python tools/audit.py 4 once
    python tools/usage.py
    python tools/compare.py

网络、缓存时间、模型版本和输入提取方式均可能影响结果。统计基于已见过的样本，不作为新样本保证。
