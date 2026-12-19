# Pharking · 药物警戒文献抽取与复核原型

[**当前说明与实验边界**](CURRENT.md) · [**工作台源码**](Pharking/) · [**下载工作台**](https://aiyana987.github.io/Pharking-Demo/Pharking-Workbench.zip?v=378037d4c3b5) · [**80 秒实机录像**](https://aiyana987.github.io/Pharking-Demo/video.html)

在一句“患者因眩晕使用制剂 B，随后出现潮红”中，眩晕是用药原因，潮红是需要核对的事件。录像中，工作台先列出用药原因，接入本机微调模型后补出潮红。复核人能回看原句、修正、排除或保留未决，再将记录导出。

| 评委可直接检查的材料 | 能说明什么 |
| --- | --- |
| [工作台图解](Pharking-Guide.pdf) · [操作指南](Pharking/JUDGES.md) | 将自己的脱敏文段交给工作台，核对候选、出处与人工修改记录。 |
| [交互回放](https://aiyana987.github.io/Pharking-Demo/) · [单页案例卡](Pharking-Case.pdf) | 24 段自写样例的历史回答。“耳聋”是模型将研究计划误当成已发生事件的例子。 |
| [AStudio 任务与只读工具](Pharking/astudio/) · [研究报告第 4 页](Pharking-Research.pdf#page=4) | AStudio 与 Spark-X2.6 在指定自写案例中补读原句、核对归属。未与工作台或微调模型打通。原生执行记录作为活动私密附件交给主办方。 |
| [系统架构与模型评测](Pharking-Research.pdf) · [统计表](Pharking-Metrics.csv) · [统计原值](Pharking-Metrics.json) | 模型抽取实验与本地工具回放独立计量。开发期完成两次监督指令微调。工作台反馈只生成可撤销的待审批快照，未用于新一轮训练。 |

## 复现

Windows 推荐 Python 3.13。完整解压后双击 `Pharking/harness/start-practice.cmd` 进入内存演练，或用 `Pharking/harness/start-review.cmd` 在本地处理新文献。基础流程无需显卡、密钥或 PyTRIO 账号。[扫描识别组件](https://github.com/Aiyana987/Pharking-Demo/releases/tag/workbench-imports-v2) 和 [4B 微调参数及重建工具](https://github.com/Aiyana987/Pharking-Demo/releases/tag/pharking-4b-r5) 按需获取。

在仓库根目录、完整解压后的外层或内层 Pharking 目录直接运行

```sh
python -m unittest discover
```

**应发现 127 项。显示 Ran 0 tests 即验收失败。** 干净的 Python 3.13 环境通过 90 项，37 项因可选依赖缺失跳过。完整依赖环境通过 127 项。根目录的发现入口转到工作台 13 个实际测试模块。文件核对见 [分发清单](Pharking/MANIFEST.sha256)。

## 研究结果

本地 4B 八位量化模型 F1 为 **65.79%（128 段公开英文、曾用于前轮诊断、非全新盲测，漏 54 组、多列 50 组）**。其中 10 组把否定或推测误作肯定。冻结评测与工作台提示不同。24 段自写难例中本地 4B 为 64.29%，DeepSeek Flash 为 95.65%。

35B 原版与微调路径原样 F1 为 5.95% 和 61.20%。事后仅去外层代码框分别为 47.32% 和 61.20%。微调路径含试跑的模型标识逐字回显为 0/160，不能依靠响应独立确认权重身份。详见 [原始对照](Pharking/archive/model/r6-summary.md)。

没有专业人员节时、总成本降低或临床有效性的实测结论。请只使用获授权的脱敏资料。[数据来源与用途限制](Pharking/DATA-NOTICE.md)

工作台 ZIP 的 SHA-256 为 `378037d4c3b52b9b97a66225b368d2e619af29ec8dbb0e0f82b375b5fb664048`。
