# Pharking 4B · 模型可选组件

使用工作台和查看实测回放都无需安装此组件。只有希望在本机运行微调后的 Qwen3.5-4B 时才需要下载。组件在 Windows x64、Python 3.13、RTX 4060 Laptop 与 llama.cpp b13510 Vulkan 环境验证。

## 公开下载方式

从 [Pharking 4B 发布页](https://github.com/Aiyana987/Pharking-Demo/releases/tag/pharking-4b-r5) 下载 Pharking-4B-Rebuild.zip 和 Pharking-R5-F32.gguf，再按工具包内说明选择上游底座和 Windows 运行库。用该工具重建时无需下载下面所述的分片。下文的分片方式供持有原始离线拷贝的开发者使用。

## 选择一个版本

| 组件 | 所需分片 | 合并后底座 | 微调参数 | 实测范围 |
|---|---:|---:|---:|---|
| Q8_0 | 4 | 5.16 GB | 179 MB | 152 段重复推理，整批与首次逐字相同 |
| BF16 | 7 | 9.70 GB | 179 MB | 本机 19 层放入 GPU，中英文各一例，仅证明加载及推理可用 |

两个版本共用 Pharking-R5-F32.gguf。BF16 指底座的主要权重精度。为保留输出层增量，已将原共享词嵌入复制为独立输出层。两个底座均仅处理文字，均需要加载微调参数。单独使用底座无法复现这里的展示。保留分片和合并文件时，请分别预留约 12 GB 或 22 GB 磁盘空间。显卡还要容纳上下文与计算缓存。模型文件大小不等于显存需求。

## Windows 安装

1. 将 Pharking-Model-Tools.zip 解压到短路径。把所选格式的全部分片、Q8_0.json 或 BF16.json 以及共用的 Pharking-R5-F32.gguf 放到 assemble_model.py 旁边。
2. 下载 [llama.cpp b13510 Windows Vulkan x64 原版运行库](https://github.com/ggml-org/llama.cpp/releases/download/b13510/llama-b13510-bin-win-vulkan-x64.zip)，保留压缩包原名放在同一目录。使用 Python 3.11 或更新版本，在该文件夹执行 `python assemble_model.py Q8_0` 或 `python assemble_model.py BF16`。脚本核验分片、合并文件、微调参数和运行库的 SHA-256 后安装。不会联网。
3. Q8 双击 start-model-api.cmd，BF16 双击 start-bf16-api.cmd。一次只启动一个。服务仅在本机 127.0.0.1:19439 监听。复制窗口里显示的地址、模型名和临时密钥到工作台「模型接入」。使用完毕回到控制台按回车退出。
4. 推荐先试 1 到 3 句。运行配置的上下文为 2,048 个分词单位，个别文本可能超限，遇到报错请缩短输入。真实接口使用面向通用模型的补充提示，冻结评测使用训练时提示，二者不能逐条等同。

## 来源和限制

- 底座来自 [Unsloth Qwen3.5-4B-GGUF](https://huggingface.co/unsloth/Qwen3.5-4B-GGUF)。上游为 [Qwen/Qwen3.5-4B](https://huggingface.co/Qwen/Qwen3.5-4B)。保留上游 Apache 2.0 许可。修改包括复制输出层权重、独立命名以及转换单独的 LoRA 增量参数。底座本身没有合并增量。
- 训练样本来自 PHEE 与团队补充材料。请先核实适用许可。未附原始训练集、账号、个人文献或平台密钥。无临床验证，不宜代替人工复核。
- 正式数据仅有 Q8 的 152 条复测。BF16 本机混合加载首条约 23.27 秒，第二条约 6.07 秒。不能用两条短句推导整批速度或准确性。
