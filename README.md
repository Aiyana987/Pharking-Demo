# Pharking · 药物安全文献复核工作台

[**打开交互演示**](https://aiyana987.github.io/Pharking-Demo/)　·　[**80 秒实机录像**](https://aiyana987.github.io/Pharking-Demo/video.html)　·　[下载工作台](https://raw.githubusercontent.com/Aiyana987/Pharking-Demo/main/Pharking-Workbench.zip)　·　[一页案例卡](Pharking-Case.pdf)

[**研究报告 · 9 页**](Pharking-Research.pdf)　·　[**工作台操作图解 · 4 页**](Pharking-Guide.pdf)　·　[下载统计表](Pharking-Metrics.csv)　·　[原始汇总数据](Pharking-Metrics.json)

[工作台与离线 OCR 组件](https://github.com/Aiyana987/Pharking-Demo/releases/tag/workbench-imports-v2)　·　[4B 微调参数与 Q8、BF16 重建工具](https://github.com/Aiyana987/Pharking-Demo/releases/tag/pharking-4b-r5)

一条文献记录里，哪些词描述了用药原因，哪些词描述了用药后发生的事？Pharking 把每条候选和原句放在一起，供复核人核对、修订、排除和导出。复核人授权保留的修改可进入训练候选池。

研究报告第 3 页介绍原文定位、抽取和复核架构，第 4 页记录 AStudio 平台查证与工具调用，第 5–7 页列出训练配置、精确率、召回率、F1、成本及耗时，第 8 页分析错误和反馈流程。两次开发期微调均由独立训练脚本完成。工作台的反馈演练只生成待审批任务，未用本轮人工反馈再次训练。

## 下载包完整性更新

请重新下载最新的 [Pharking-Workbench.zip](https://aiyana987.github.io/Pharking-Demo/Pharking-Workbench.zip)，解压到新文件夹。原有运行库和个人记录请先保留。包内含 13 个测试文件、127 项测试、启动与审计脚本及文字 PDF 和 Office 解析依赖。双击 setup-offline.cmd 可在断网环境自检。图片和扫描件另需可选 OCR 组件，详情见包内 README.md。

在 Pharking 文件夹执行 python -B -X utf8 -m unittest discover -v。未安装扫描识别或专项训练依赖时，对应测试标为跳过。评委演练无需 PyTRIO 账号。

SHA-256　df9f23ead961ae45ad82b2fa1881e282455803409ab4a9ddc8af8cfd5d584988

已复核全部 127 项测试。无外部依赖的 Python 3.13 环境通过 90 项，其余 37 项需要可选依赖。完整测试环境通过 127 项。包内 MANIFEST.sha256 列出各文件的校验值。扫描件和图片的可选离线组件见 [发行页](https://github.com/Aiyana987/Pharking-Demo/releases)。

[下载 4B 微调参数和本地重建工具](https://github.com/Aiyana987/Pharking-Demo/releases/tag/pharking-4b-r5) · 可选 Q8_0 或 BF16 底座。基础演练无需下载大模型。

## 两种体验方式

**在浏览器里核对一次判断。** 选择一个自写样例，在原文旁对照模型的实测输出。页面包含 24 段中英文自写材料、6 种方法的对照结果和公开英文材料的汇总统计。这里回放已经完成的推理，无需登录或填写密钥。也可[下载离线网页](https://raw.githubusercontent.com/Aiyana987/Pharking-Demo/main/Pharking-Judge.html)后用浏览器打开。

**用工作台跑自己的文本。** 在安装了 Python 3.11 或更高版本的 Windows 电脑上解压，打开 Pharking 文件夹。

1. 双击 `harness/start-practice.cmd`，用预置材料完成核对与导出。演练记录只保存在内存中。
2. 双击 `harness/start-review.cmd`，粘贴下一段自写材料。基础提取可离线运行。可选的文档解析、模型接口与安装说明见 `00-START-HERE.txt`。
3. 选择原句，核对候选，确认或改判，导出 CSV 表格或带操作历史的 JSON 文件。若另接模型，请先确认发送范围和服务地址。

> The patient received Tablet B for vertigo and subsequently reported flushing.

在[录屏](Pharking-Demo.mp4)中，本机算法提取了用药原因 vertigo。接入本地运行的 4B 微调模型后，工作台又列出了 flushing，并保留了已有记录。录像为连续实机操作，无声。录屏所用的大模型需要另行配置。

## 结果怎么读

在 128 段公开英文文献上，药名、结果原词、陈述状态全部吻合才计为命中。8 位量化的 4B 微调模型列出 150 组，命中 100 组，参考答案有 154 组。精确率为 100/150，召回率为 100/154，两者的调和平均数 F1 为 65.79%。24 段自写难例单独计分。材料用于开发诊断，尚未验证真实工作中的节时效果。

工作台含运行源码、小型英文词段识别器与自写演练材料。英文训练语料见 [PHEE](https://zenodo.org/records/7689970)，来源说明随包提供。请只使用获授权且已脱敏的材料。工具用于科研文献复核，不判断药物因果关系或个例上报资格。
