# Pharking · 药物警戒文献复核原型

[当前交付说明](CURRENT.md) · [评委操作指南](JUDGES.md) · [实机录像](https://aiyana987.github.io/Pharking-Demo/video.html) · [交互回放](web/judge.html)

工作台把药物、用药原因和事件线索定位到原句。复核人核对患者归属与否定，确认、补录或排除后导出带出处的 CSV 或含操作记录的 JSON。团队完成了两次独立的监督指令微调。AStudio 与 Spark-X2.6 用于限定案例的独立取证实验，未与工作台或微调模型联动。

## 运行

推荐 Windows 和 Python 3.13。公开工作台包已附文字 PDF 与 Office 解析器。仅克隆研发源码时先执行 `python -m pip install -r requirements.txt`。基础演练无需显卡、训练平台账号或密钥。

1. 完整解压，在 Pharking 文件夹双击 [演练入口](harness/start-practice.cmd)。在内存库中核对、修改、导出，查看授权与撤回如何改变本地待审批快照。演练不会上传或训练。
2. 用 [常规工作台](harness/start-review.cmd) 导入获授权、已脱敏的材料。记录保存在本机 harness/runtime/pv.sqlite3。可选接入兼容 OpenAI 的服务，联网调用会发送已确认的选段并可能计费。
3. 双击 setup-offline.cmd 检查基础解析。扫描页和图片需另装 [Windows 离线识别组件](https://github.com/Aiyana987/Pharking-Demo/releases/tag/workbench-imports-v2)。将 wheels 文件夹放到该脚本旁再运行。可选 [4B 本地模型](local_model/README.md) 单独提供。

## 验收

运行 `python -m unittest discover`。应发现 127 项，0 项为失败。干净的 Python 3.13 环境中 90 项通过、37 项跳过，依赖完整时 127 项通过。跳过项不计作通过。运行 `python -m harness --transport stdio` 可独立验证本机只读工具。

## 结果范围

本地 4B 冻结评测的 F1 为 **65.79%（128 段公开英文、曾用于前轮诊断、非全新盲测，漏 54 组、多列 50 组）**。把否定或推测误作普通陈述的情况有 10 组。工作台接口提示与评测不同。未证明专业人员节时、反馈带来提升或系统可自动上报。详见 [结果与限制](CURRENT.md) 和 [数据说明](DATA-NOTICE.md)。
