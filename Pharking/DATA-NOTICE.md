# 数据与复现说明

英文基础词段模型在 Zhaoyue Sun 等公开发布的 [PHEE 研究语料](https://zenodo.org/records/7689970) 上训练。见[原始论文](https://arxiv.org/abs/2210.12560)与[作者仓库许可](https://github.com/ZhaoyueSun/PHEE/blob/master/LICENSE)。仓库许可署名为 Copyright (c) 2025 Sun Zhaoyue。使用的是上述固定版本数据。原始包 SHA-256、划分和本机计算结果在 model/metrics.json。此包不包含原始论文、PHEE 标注与测试集、第三方训练框架代码或模型分词器。

原语料从已经包含事件的英文句子中标注多个层级。当前抽取针对 Treatment.Drug、Treatment.Disorder 和 Effect。Effect 可包含治疗结果等内容，不能直接解读为药品不良反应。严格词段评测要求预测字符范围和类别同时正确。基础词段模型仅使用训练划分，本包权重包含词段特征。原文使用、标注、权重再分发和云端训练许可需按实际场景分别核实。

工作台演练、AStudio 样例和 24 段自写难例均为团队编写。训练指令还使用了公开标注。128 段英文评测材料曾用于前轮诊断，非独立盲测。不能据此推断医学事实、临床安全性或实际审核耗时。相似修订按文本重合检索，未进行在线权重更新。

[Qwen3.5-4B](https://modelscope.cn/models/Qwen/Qwen3.5-4B) 的分词资源仅用于离线格式检查。[PyTRIO 官方示例](https://docs.pytrio.com/guide/get-started/quick-start) 用于比对训练接口和位移权重。服务额度、联网训练、模型推理和实机平台执行均无随包凭据。
