# 脚本用法与检查范围

两个脚本均沿用本机 Python，不调用模型 API，不修改输入文件。先定位本技能安装目录，再使用绝对路径调用；不要假设当前工作目录就是技能目录。输出文件存在时默认拒绝覆盖，明确需要更新该输出时才传 `--overwrite`。

## 1. 提取范文或材料

```bash
python3 /absolute/skill/scripts/extract_sources.py \
  --role reference --out /project/writing/templates/example/v001/reference-sources.json \
  /project/reference.md

python3 /absolute/skill/scripts/extract_sources.py \
  --role material --out /project/writing/tasks/task1/material-sources.json \
  /project/materials.docx /project/data.csv
```

`--role` 必填：范文用 `reference`，本次事实材料用 `material`。输出来源使用 R001／M001 等 ID，单元使用 `R001.U0001` 等 ID。多个来源在同次调用中依次登记；重新组织文件列表会改变编号，因此后续以已保存清单为准，不凭编号猜测来源。

MD/TXT/CSV/TSV/DOCX 使用标准库。PDF 需要可用的 PyMuPDF 或 pypdf，XLSX 需要 openpyxl。缺依赖或读取失败会写入实际状态，不把不存在的能力当成已经完成。无法读取字节的来源 `sha256=null`。

文本默认识别 Unicode BOM 或按 UTF-8 读取；已知旧文件编码时可明确传 `--encoding gb18030` 等参数。解码失败不会静默替换字符，先核对编码再继续。

退出码：`0` 所有来源提取状态为 ok；`1` 清单已写入，但至少一个来源部分完成、失败或需识别；`2` 参数或输出失败。检查生成的警告和覆盖范围后再进入语义分析。

## 2. 检查模板分析

```bash
python3 /absolute/skill/scripts/writing_checks.py blueprint \
  --blueprint /project/writing/templates/example/v001/blueprint.json \
  --sources /project/writing/templates/example/v001/reference-sources.json \
  --out /project/writing/templates/example/v001/blueprint-check.json
```

检查 ID、章节／段落／句子映射、真实来源引用、原文覆盖及摘要值。引用要包含原始 Markdown 标记等非空白文字，否则会报告未覆盖。程序检查的是分析记录相对提取清单的覆盖，不证明原文提取无遗漏，也不判断分句、功能和逻辑分析是否正确。

读取失败或需要 OCR 的来源阻止完整验收；partial 来源明确提示。排除单元会显示排除状态，不能拿排除后的记录宣称已覆盖全部实质内容。

## 3. 记录确认指纹

```bash
python3 /absolute/skill/scripts/writing_checks.py fingerprint \
  --blueprint /project/writing/templates/example/v001/blueprint.json
```

获取实际 `blueprint_sha256` 后，把用户真实确认依据写入 `confirmation`。该指纹排除顶层 `status` 和 `confirmation` 字段。程序验证元数据一致，不代表它能证明用户实际说过某句话，也不能替用户确认。

## 4. 检查确定的术语变体

```bash
python3 /absolute/skill/scripts/writing_checks.py terms \
  --draft /project/writing/tasks/task1/draft.md \
  --glossary /project/writing/glossary.json \
  --out /project/writing/tasks/task1/term-check.json
```

只报告 `forbidden_forms` 中的形式及位置，不自动替换。代码块、行内代码与链接 URL 排除，链接显示文字仍检查。中文使用 literal；英文可选择 word。`exceptions[].contains` 按原始同一物理行区分大小写匹配；跨行、语义或概念例外需另行判断。

空术语表不表示术语一致性已完成核验，只表示没有可执行的既定规则。报告跳过规则与例外，防止误以为全文所有概念都已检查。

英文 word 边界使用 ASCII 字母、数字和下划线，允许英文词项与中文相邻。Markdown 跳过识别是标准库的实用实现，不是完整 CommonMark 解析器；复杂嵌套和异常标记仍需复核。

## 5. 检查成稿证据记录

```bash
python3 /absolute/skill/scripts/writing_checks.py evidence \
  --map /project/writing/tasks/task1/evidence-map.json \
  --materials /project/writing/tasks/task1/material-sources.json \
  --draft /project/writing/tasks/task1/draft.md \
  --out /project/writing/tasks/task1/evidence-check.json
```

检查当前正文摘要值、成稿引用、来源角色、材料原句、记录覆盖及推论所需说明。pending／conflict 项会作为待解决问题返回非零状态，这是保留缺口的正确行为，不能为得到 0 而把它们改成 supported。

每个事实的来源还需语义核查：引用确实存在不等于支持该断言。`structural`、`transition` 标签不允许用来隐藏实质事实。

## 检查脚本的退出码

`writing_checks.py`：`0` 没有 error（仍可能有 warning）；`1` 发现需要处理的问题；`2` 输入、参数或输出错误。报告保留 `scope=mechanical_only` 与 `semantic_review=required`。把结果与实际语义复核一起写入检查说明，不能只引用进程退出码作为质量结论。
