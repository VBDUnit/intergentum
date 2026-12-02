<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Intergentum secure harness

<p align="center"><sub><b>English</b> · <a href="README.ru.md">Русский</a> · <a href="README.zh-CN.md">简体中文</a> · <a href="README.es.md">Español</a> · <a href="README.hi.md">हिन्दी</a> · <a href="README.ja.md">日本語</a> · <a href="README.de.md">Deutsch</a> · <a href="README.fr.md">Français</a> · <a href="README.pt-BR.md">Português (Brasil)</a> · <a href="README.pl.md">Polski</a></sub></p>

**Intergentum is a modular system for working with a swarm of AI agents.** Connect a model and work with agents in the built-in web interface, or embed Intergentum in your own application. The Python standard library is all you need to run Intergentum.

**Alpha version**

[**Quick start**](#quick-start) · [Working with the swarm](#working-with-the-swarm) · [Multimodality](#multimodality) · [Security](#security) · [Debugging](#pause-debug-and-rewind) · [Embedding](#modules-and-embedding)

![Creating agents and assigning skills on the canvas](assets/swarm.webp)

## Quick start

Intergentum requires **Python 3.11 or later** and runs without third-party packages.

Install Intergentum from PyPI, then start it from your terminal.

```sh
pip install intergentum
intergentum
```

<details>
<summary><b>Run from source</b></summary>

Download the repository.

| Platform | Launch from the repository root |
|---|---|
| Windows | Double-click `launch.bat` |
| macOS | Open `launch.command` |
| Linux | Run `./launch.sh` |

</details>

The web interface opens in your browser.

1. Select `inference` in **Files and settings**. Use the right-hand panel to connect a local model or a cloud AI provider.
2. Drag the canvas with the left or middle mouse button and zoom with the scroll wheel. In the **Hello!** panel, click **Create agent** and type a message in the new chat.

By default, your first agent is a concierge. It takes your task and selects subagents with the roles and skills the task needs.

## Working with the swarm

**Each agent on the canvas is a chat.** As the agent works, its feed shows messages, tool calls, and results. Type directly in the message field to talk to the concierge or any of its subagents.

When an agent calls a tool or creates a subagent, a new node appears on the canvas. Zoom out to see the whole team. Double-click a node to zoom in and read the conversation, inspect an image, or browse a finished document.

Intergentum comes with roles and skills for researching sources, preparing documents, and working with media and 3D. One agent can gather material for a report while another lays out the document and checks the pages. You can also build a team yourself. Create agents, drag roles and skills onto them from the palette, and draw links between agents that need to exchange messages.

<details>
<summary><b>Agent links and rooms</b></summary>

The tree shows which agent or tool created each node. You can add links for exchanging messages on top of that tree. A link grants permission to call `send_message` with a specific recipient. A predefined graph and subagents created as work progresses can coexist within the same task.

You can place a team in a separate room. From outside, the room appears as a single tool with its own message feed. Inside, it has its own agents and tools. Rooms can be nested.

</details>

## Multimodality

Text and binary data coexist in messages at the kernel level. A document, image, audio clip, or 3D model can appear in the feed alongside a task. Tools work with that data and return their results to the chat.

![An agent renders a scene and receives an image of a radio](assets/render.webp)

| Data | What you can ask an agent to do |
|---|---|
| Images and animation | Crop an image, check exposure with a histogram, or put together an animation |
| Documents and spreadsheets | Read a PDF, extract data from an XLSX file, or lay out a DOCX report or PPTX presentation |
| Archives | Inspect the contents of a ZIP or RAR archive and extract selected documents |
| Video and audio | Make a storyboard with timecodes, find a particular frame, generate a spectrogram, or trim silence |
| 3D and CAD | Model a part to specified dimensions, check its geometry, and render it from several angles |

![Spectrogram of the two channels of a stereo recording](assets/spectrogram.webp)

<details>
<summary><b>How data reaches the model</b></summary>

The kernel selects a chain of conversions based on the model’s capabilities. If a message contains an STL file, for example, the 3D module can render a view of the part and the images module can prepare a PNG for a vision-capable model. Audio can be represented as a spectrogram, including a text-based spectrogram for text-only models. Tools can still access the original file.

</details>

## Security

An agent’s permissions determine which tools it can **see** and call. You can restrict the accepted argument values for each tool. For instance, you can let a researcher use search and allow a report editor to write only to the working directory. If an argument falls outside the allowed range, Intergentum rejects the call before the tool runs.

Intergentum includes sandboxes for **Typhon**, a restricted subset of Python for running code. **TyphonLight** lets agents perform calculations and process text. **TyphonHeavy** also provides access to permitted files and libraries. For commands and pipelines, **SafeShell** provides a virtual shell with its own command implementations.

![Sandboxes, tool permissions, and acts for external interaction](assets/security-en.svg)

Access to the outside world goes through *acts*. Reading a file, making a network request, starting a process, and even getting the current time go through a common kernel gateway. Tools use the same mechanism to work with virtual disks and read feed attachments as files.

## Pause, debug, and rewind

The **Timeline** tab lets you pause the whole system, set a breakpoint, download a snapshot, or start recording. If an agent comes back with an unexpected result, move the slider to just before the tool call. The canvas shows which messages the agent had received, what it passed to the tool, and when the result arrived.

![Inspecting agent state in a saved recording](assets/rewind.webp)

Scrub through the recording to see what was happening in the swarm. To resume work from a selected frame, click **Return here**. Intergentum restores its internal state. External changes persist, so a message that was already sent stays with its recipient.

The `loop_guard` module detects repetition in generated output and in the agent’s feed, including repeated calls that produce the same result. Depending on the selected policy, it can remove the repeated fragment, redirect the agent’s attention with a short message or a picture of a cat, restart the step, or stop the agent.

The `idle_guard` module monitors idle agents. It checks who agents are waiting for and which agents may have finished without reporting back.

## Modules and embedding

Intergentum consists of a microkernel and pluggable modules. The web interface ships as a module and is enabled by default. You can also run Intergentum as a service or embed it in an application as a Python library.

Modules add tools, roles, skills, format support, model connectors, and interface components. Built-in modules cover multimodal context compression, token and budget tracking, and recording and restoring state. You can select the modules an application needs and add your own.

You can configure Intergentum through the web interface or by editing TOML files. For initial setup, consult the practical guides in [`docs_ru/guides`](https://github.com/VBDUnit/intergentum/tree/main/docs_ru/guides) or ask your AI assistant to read them. They show how to run Intergentum without the GUI, change which formats it supports, create a module with tools, and disable modules you don’t need.

If your task calls for a custom module, tool, or agent role, ask your assistant to read the relevant `SKILL.md` files in [`.claude/skills`](https://github.com/VBDUnit/intergentum/tree/main/.claude/skills). They cover the development conventions for extending Intergentum.

**An Intergentum instance can itself act as a tool.** For example, you can assemble a research team in a separate instance and call it as one tool that takes a question and returns a report. MCP integration works in both directions. Intergentum can use external tools and expose its own.

[Documentation in Russian](https://github.com/VBDUnit/intergentum/tree/main/docs_ru) · [Concept](https://github.com/VBDUnit/intergentum/tree/main/docs_ru/canon/concept) · [Architecture](https://github.com/VBDUnit/intergentum/tree/main/docs_ru/canon/architecture) · [Modules](https://github.com/VBDUnit/intergentum/tree/main/modules)

## Authorship and license for ИНТЕРГЕНТУМ (INTERGENTUM)

Intergentum was created by Dmitry Moskvin (VBDUnit).

[Article about Intergentum on Habr (in Russian)](https://habr.com/ru/articles/1105070/)

The code is licensed under [Apache 2.0](https://github.com/VBDUnit/intergentum/blob/main/LICENSE). The documentation is licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
