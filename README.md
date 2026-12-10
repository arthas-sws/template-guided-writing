# template-guided-writing · 范文拆解与材料写作

从一份完整范文中提取**整体框架、段落目的、逐句话语逻辑、可复用表达和术语规则**，再用新材料完成相同的写作任务。主要用于本地或服务器 Codex，默认交付 Markdown／纯文本。

它沿用当前 Codex 模型。Python 脚本负责原文提取、来源定位、覆盖检查和确定性术语核对；不需要额外模型 API，也不会自动执行附带的上游项目。

## 能做什么

| 需求 | 处理方式 |
|---|---|
| 拆解写好的范文 | 保存全篇结构、每段任务，以及每句话的原文、功能、承接对象、逻辑关系和新增信息 |
| 把新材料套入模板 | 先按段落分配材料，再保持逻辑起草；句数与措辞可随材料调整 |
| 统一前后术语 | 为每个项目维护标准名称、定义、缩写、允许别名和确定错误的变体 |
| 防止范文事实进入新稿 | 分开记录范文来源与事实材料，追踪新稿的事实依据和有限推论 |
| 材料不足或互相矛盾 | 先完成有依据的部分，列出缺口与冲突，保留计划／已完成等状态差异 |
| 后续复用和修改 | 保存模板版本、确认记录和项目术语；复用时不重复询问已确认内容 |

首份模板分析默认集中确认一次，再保存确认状态供后续复用。用户明确要求本轮直接完成时，会记录授权并继续。脚本检查通过只表示记录一致；逻辑、事实支持强度与概念含义仍需语义复核。

## 安装到本地或服务器 Codex

需要 Git 和 Python 3.10 或更新版本。若已下载本仓库，直接在仓库目录运行安装命令即可。

当前 Codex 的用户级本地技能目录为 `~/.agents/skills/`，项目级目录为项目内的 `.agents/skills/`。安装脚本会创建其中的 `template-guided-writing` 目录；`--dest` 接收的是**最终技能目录的完整路径**。路径规则及调用方式见 [OpenAI 官方技能文档](https://learn.chatgpt.com/docs/build-skills#where-codex-loads-local-skills)（核对日期：2026-12-10）。

### Windows PowerShell

```powershell
New-Item -ItemType Directory -Force "$HOME\src" | Out-Null
git clone https://github.com/arthas-sws/template-guided-writing.git "$HOME\src\template-guided-writing"
Set-Location "$HOME\src\template-guided-writing"
py -3 .\scripts\install_skill.py --dest "$HOME\.agents\skills\template-guided-writing"
```

安装后的入口为：

```text
C:\Users\你的用户名\.agents\skills\template-guided-writing\SKILL.md
```

如果 Python 使用 `python` 命令启动，把上面的 `py -3` 替换成 `python`。

### Linux／macOS／服务器

```bash
mkdir -p "$HOME/src"
git clone https://github.com/arthas-sws/template-guided-writing.git "$HOME/src/template-guided-writing"
cd "$HOME/src/template-guided-writing"
python3 scripts/install_skill.py --dest "$HOME/.agents/skills/template-guided-writing"
```

安装后的入口为 `~/.agents/skills/template-guided-writing/SKILL.md`。不传 `--dest` 时也使用这个默认位置。

### 只在某个项目内使用

在下载的仓库目录运行，并把路径替换成目标项目：

```bash
python3 scripts/install_skill.py --dest "/absolute/path/to/project/.agents/skills/template-guided-writing"
```

安装器会复制 `SKILL.md`、许可证、界面配置、全部参考文件、JSON 模板、脚本及上游来源快照。它不会覆盖已有目标、修改 Codex 配置、安装依赖或搬动项目材料。

**在运行 Codex 的同一个环境里安装。** Windows、WSL、远程服务器和容器各有自己的用户目录。在 Windows 安装不会自动进入 WSL 或远程服务器；在 ChatGPT 中拥有同名技能也不表示服务器已有本地文件。

### 验证是否找到

在 Codex 输入 `/skills`，或输入 `$template-guided-writing`。如果尚未出现，重新启动该环境中的 Codex。也可以直接让 Codex 读取安装后的 `SKILL.md` 完整路径，并按其相对路径读取配套资源。

安装器默认拒绝重复安装。更新时先更新源码仓库，把旧安装目录备份到技能扫描目录之外，再运行安装命令，避免两个同名副本同时出现。项目材料保存在项目的 `writing/` 中，不应写入技能安装目录。

## 使用示例

以下提示词发送给 Codex；文件路径替换成实际路径。

### 1. 拆解新范文

```text
$template-guided-writing
请分析 ./范文.md，附加要求在 ./要求.txt。
先给分析概览，完整保存整体框架、逐段逐句逻辑、可复用表达和术语规则。
分析结果放在 ./writing/，等我确认后再标记为可复用模板。
```

### 2. 复用模板写新材料

```text
$template-guided-writing
使用 ./writing/templates/example/v001/ 中已确认的模板，
根据 ./材料.docx 和 ./数据.xlsx 起草。
沿用 ./writing/glossary.json，逻辑保持一致，句数和措辞可以调整。
交付 Markdown 正文及简短检查报告，材料缺口明确列出。
```

### 3. 已明确授权一次完成

```text
$template-guided-writing
范文是 ./范文.md，新材料是 ./材料.md。
本轮授权你完成拆解后直接起草，不等待中途确认。
保留完整分析和事实依据，列出模板缺陷及材料缺口。
```

## 输入支持与边界

| 输入 | 支持情况 |
|---|---|
| Markdown、TXT、CSV、TSV | Python 标准库读取，保留原文单元与行／表格位置 |
| DOCX | 标准库读取正文、表格及可提取的附属文字；记录显式字体字号等信息，复杂对象或修订可能标记为部分提取 |
| 文字 PDF | 需安装 `pypdf` 或 PyMuPDF，逐页提取文本；版面阅读顺序仍要复核 |
| XLSX | 需安装 `openpyxl`；区分公式和已有缓存值，不计算公式 |
| 扫描 PDF／图片 | 当前提取脚本不含 OCR；缺文字时标记 `needs_ocr`，识别结果须另外核实 |

仅处理 MD／TXT／CSV／TSV／DOCX 时不需要安装第三方 Python 库。需要 PDF 和 XLSX 时，可按所用 Python 环境安装：

```bash
python3 -m pip install pypdf openpyxl
```

Windows 使用 `py -3 -m pip install pypdf openpyxl`。安装器不会自动运行这些命令。

默认成品为 Markdown／纯文本，保留标题、段落、表格和列表。这些格式不承载实际字体字号。当前包不承诺 DOCX 模板格式保真，也不把“能读 DOCX”当作“已经实现 Word 排版输出”。

## 输出与文件说明

| 文件或目录 | 用途 |
|---|---|
| `SKILL.md` | Codex 读取的主流程 |
| `references/` | 模板拆解、材料起草、质量复核、格式与脚本规则 |
| `assets/*.template.json` | 模板蓝图、术语表、项目状态和证据映射的空白结构 |
| `scripts/extract_sources.py` | 原文提取、来源摘要值和定位锚点 |
| `scripts/writing_checks.py` | 蓝图覆盖、术语变体、事实引用及版本记录检查 |
| `scripts/install_skill.py` | 本地复制安装，不覆盖已有目标 |
| `assets/upstream/` | 四组上游来源的固定版本快照及逐文件校验清单 |

项目默认保存 `writing/project.json`、`writing/glossary.json`，每个模板版本保存 `analysis.md`、`blueprint.json`、`reference-sources.json`；每次写作保存 `material-sources.json`、`material-plan.md`、`draft.md`、`evidence-map.json` 和 `checks.md`。用户已有目录组织可以保留。

脚本的完整命令及退出码见 [脚本说明](references/script-guide.md)。如需先查看帮助：

```bash
python3 scripts/extract_sources.py --help
python3 scripts/writing_checks.py --help
python3 scripts/install_skill.py --help
```

## 开源来源与许可

本项目原创代码和文档采用 [MIT License](LICENSE)。已保存的第三方内容保留各自版权及许可证：

| 来源 | 借鉴内容 |
|---|---|
| [dimonier/skills · reverse-engineering-texts](https://github.com/dimonier/skills) | 从文本逆向提取写作结构、论点与证据关系 |
| [Aid-On/templex](https://github.com/Aid-On/templex) | 模板抽取、槽位描述、结构迁移 |
| [vale-cli/agent-tools](https://github.com/vale-cli/agent-tools) | 可核验的写作规则、项目术语与误报边界 |
| [eigenpal/docx-template-skill](https://github.com/eigenpal/docx-template-skill) | 固定文本／变量／重复结构的区分，作为后续 Word 扩展参考 |

四组快照共保留 59 个源文件。精确版本、范围、许可证说明和 SHA-256 见 [上游来源说明](references/upstream-sources.md) 及 [清单](assets/upstream/manifest.json)。上游包中的内嵌依赖可能有单独许可证，例如 pako 的 MIT AND Zlib；本项目 MIT 许可证不替换这些声明。

这些 ZIP 是参考资料，不是运行依赖，不会被自动解压安装或执行。
