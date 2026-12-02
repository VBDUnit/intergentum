<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Intergentum secure harness

<p align="center"><sub><a href="README.md">English</a> · <a href="README.ru.md">Русский</a> · <b>简体中文</b> · <a href="README.es.md">Español</a> · <a href="README.hi.md">हिन्दी</a> · <a href="README.ja.md">日本語</a> · <a href="README.de.md">Deutsch</a> · <a href="README.fr.md">Français</a> · <a href="README.pt-BR.md">Português (Brasil)</a> · <a href="README.pl.md">Polski</a></sub></p>

**Intergentum 是一套用于协作管理 AI 智能体集群的模块化系统。** 接入模型后，可以通过内置的网页界面与智能体协作，也可以将 Intergentum 嵌入自己的应用。运行 Intergentum 只需 Python 标准库。

**Alpha 版**

[**快速开始**](#快速开始) · [集群协作](#与智能体集群协作) · [多模态](#多模态) · [安全](#安全) · [调试](#暂停调试与回溯) · [嵌入](#模块与嵌入)

![在画布上创建智能体并分配技能](assets/swarm.webp)

## 快速开始

启动只需 **Python 3.11 或更高版本**，无需安装第三方软件包。

在终端中依次运行以下命令，从 PyPI 安装并启动 Intergentum。

```sh
pip install intergentum
intergentum
```

<details>
<summary><b>从源码启动</b></summary>

下载此仓库。

| 平台 | 在仓库根目录中启动 |
|---|---|
| Windows | 双击 `launch.bat` |
| macOS | 打开 `launch.command` |
| Linux | 执行 `./launch.sh` |

</details>

启动后，浏览器会自动打开 Web 界面。

1. 在 **Files and settings** 面板中选择 `inference`，然后在右侧面板中接入本地模型或云端 AI 服务。
2. 按住鼠标左键或中键拖动画布，滚动鼠标滚轮以缩放。在 **Hello!** 面板中点击 **Create agent**，然后在新建的聊天中给智能体发消息。

默认创建的第一个智能体是协调员。它接收任务，并选择具备所需角色和技能的子智能体。

## 与智能体集群协作

**画布上的每个智能体都是一个聊天窗口。** 智能体运行时，消息、工具调用和结果会出现在消息流中。直接在输入框中发送消息，即可与协调员或任意子智能体交流。

当智能体调用工具或创建子智能体时，画布上会出现一个新节点。缩小画布可查看整个团队。双击节点可放大该节点，阅读对话、查看图片或翻阅完成的文档。

Intergentum 内置了用于调研资料、编写文档以及处理媒体和 3D 内容的角色与技能。一个智能体可以为报告收集资料，另一个负责文档排版并检查页面效果。也可以自行组建团队。创建智能体，将角色和技能从面板拖放到对应的智能体上，再连接需要交换消息的成员。

<details>
<summary><b>智能体之间的连接与房间</b></summary>

树形结构展示了各节点由谁创建。可以在树上添加用于交换消息的连接。每条连接都授予向指定接收方调用 `send_message` 的权限。预先定义的图与执行过程中创建的子智能体可以在同一个任务中并存。

可以把团队放在单独的房间中。从外部看，房间是一个拥有独立消息流的工具。房间内有自己的智能体和工具。房间可以嵌套。

</details>

## 多模态

在内核层面，文本和二进制数据可共存于同一条消息中。文档、图片、音频片段或 3D 模型可以与任务说明一起出现在消息流中。工具处理这些数据，并将结果返回到聊天中。

![智能体渲染场景并收到一张收音机图片](assets/render.webp)

| 数据 | 可以交给智能体的任务 |
|---|---|
| 图像与动画 | 裁剪图片、利用直方图检查曝光或制作动画 |
| 文档与电子表格 | 读取 PDF、从 XLSX 中提取数据，或为 DOCX 报告、PPTX 演示文稿排版 |
| 压缩包 | 查看 ZIP 或 RAR 的内容并提取所需文档 |
| 视频与音频 | 制作带时间码的分镜、定位指定帧、生成频谱图或剪掉静音片段 |
| 3D 与 CAD | 按指定尺寸建立零件模型、检查几何形状并从多个角度渲染 |

![立体声录音左右两个声道的频谱图](assets/spectrogram.webp)

<details>
<summary><b>数据如何传给模型</b></summary>

内核会根据模型的能力选择一组转换步骤。例如，若消息中有 STL 文件，3D 模块可以渲染零件的视图，图像模块可以将其转换成 PNG，提供给支持图像的模型。音频可以转换为频谱图，也可为纯文本模型生成用字符表示的频谱图。工具仍可读取原始文件。

</details>

## 安全

智能体的权限决定它能**看到**并调用哪些工具。每个工具都可以限制参数的允许值。例如，可以向调研智能体开放搜索功能，并将报告编辑智能体的写入范围限制在工作目录内。如果参数超出允许范围，Intergentum 会在工具运行前拒绝该调用。

Intergentum 自带 **Typhon** 沙箱，用于执行受限的 Python 代码。**TyphonLight** 可用于计算和文本处理，**TyphonHeavy** 还可以访问获准使用的文件和库。**SafeShell** 是一个虚拟 Shell，支持命令和管道，并自带命令实现。

![沙箱、工具权限与外部交互操作](assets/security-en.svg)

系统通过 *act*（外部交互操作）访问外部资源。读取文件、发起网络请求、启动进程，甚至获取当前时间，都经过内核中的同一网关。工具也通过这一机制操作虚拟磁盘，并以文件的方式读取消息流中的附件。

## 暂停、调试与回溯

在 **Timeline** 标签页中，可以暂停整个系统、设置断点、下载快照或开始录制。如果智能体给出的结果不符合预期，可将滑块移到工具调用之前。画布会显示智能体当时收到了哪些消息、向工具传入了什么，以及何时收到响应。

![在已保存的录制中查看智能体状态](assets/rewind.webp)

拖动滑块浏览录制内容，查看集群当时的工作情况。要从选中的帧继续工作，点击 **Return here**。Intergentum 会恢复其内部状态。外部变化仍然有效，例如已经发送的消息仍会保留在接收方那里。

`loop_guard` 模块会检测生成内容和智能体消息流中的重复，包括反复调用工具且获得同一结果的情况。根据选定的策略，模块可以删除重复片段，用简短的文本或猫咪图片转移智能体的注意力，重新开始当前步骤，或停止该智能体。

`idle_guard` 模块监控处于空闲状态的智能体。它会检查智能体正在等待谁，以及哪些智能体可能已完成工作但尚未报告。

## 模块与嵌入

Intergentum 由微内核和可插拔模块组成。网页界面以模块形式提供，默认启用。也可以将 Intergentum 作为服务运行，或作为 Python 库嵌入应用。

模块可以提供工具、角色、技能、文件格式支持、模型连接器和界面组件。内置模块支持多模态上下文压缩、令牌用量与预算跟踪，以及状态记录和恢复。可以按应用需求选择模块，也可以添加自己的模块。

你可以通过网页界面或编辑 TOML 文件来配置 Intergentum。首次配置时，可以查阅 [`docs_ru/guides`](https://github.com/VBDUnit/intergentum/tree/main/docs_ru/guides) 中的实用指南，也可以请你的 AI 助手阅读。这些指南介绍了如何在无图形界面的情况下启动系统、更改支持的格式、创建包含工具的模块，以及停用不需要的模块。

如果需要自定义模块、工具或智能体角色，可以请助手阅读 [`.claude/skills`](https://github.com/VBDUnit/intergentum/tree/main/.claude/skills) 中相应的 `SKILL.md` 文件，了解扩展 Intergentum 时应遵循的开发规范。

**Intergentum 实例本身也可以作为工具。** 例如，可以在单独的实例中组建调研团队，将其作为一个工具调用，传入问题并获得报告。MCP 支持双向集成，Intergentum 既能调用外部工具，也能向其他应用提供自己的工具。

[俄语文档](https://github.com/VBDUnit/intergentum/tree/main/docs_ru) · [设计理念](https://github.com/VBDUnit/intergentum/tree/main/docs_ru/canon/concept) · [架构](https://github.com/VBDUnit/intergentum/tree/main/docs_ru/canon/architecture) · [模块](https://github.com/VBDUnit/intergentum/tree/main/modules)

## ИНТЕРГЕНТУМ (INTERGENTUM) 的作者与许可证

系统作者为 Dmitry Moskvin（VBDUnit）。

[Habr 上关于 Intergentum 的文章（俄语）](https://habr.com/ru/articles/1105070/)

代码采用 [Apache 2.0](https://github.com/VBDUnit/intergentum/blob/main/LICENSE) 许可，文档采用 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 许可。
