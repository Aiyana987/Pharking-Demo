---
name: pharking-evidence
description: Use a local read-only tool to check text-level drug and event attribution in two synthetic examples.
---

# Pharking · Evidence Review

只处理传入的 case_id。先运行 `python -X utf8 tool.py start PV-01`，指令里的编号换成实际收到的编号。返回目标药、当前句和句子总数。只能使用工具返回的文本作为证据，不能读取其他文件、联网或修改病例。若当前句没有药名、患者指代不清或存在否定，自己决定读取哪些相邻句。使用 `python -X utf8 tool.py read PV-01 1`，替换编号和句号。最多补读两句。如果环境不能运行命令，诚实报告工具不可用。禁止虚构工具返回。

对起始句中的各症状逐项复核。严格区分明确否定和信息不足。无法判断是否同一人就保留未决。输出 JSON 对象，包含 case_id，target，items 数组。每项包含 term、status（event / negated / unclear）、evidence（数组，每个对象包含整数 sid 和逐字原文 quote，列出目标词所在原句和判定需要的其他句子）、reason（一句可核实说明）。只描述文献线索，不作医学因果判断。
