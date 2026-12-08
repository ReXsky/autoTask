# GitHub AI 热度日报（定时任务）

每天 10:00（Asia/Shanghai）抓取 GitHub 上 AI 相关项目热度，生成一份 40 条的 Markdown 简报并发送给用户。

本仓库是一份「还原包」：包含抓取脚本和定时任务定义，可在一台安装了 [DeepSeek Harness](https://github.com) (DSH) 的机器上还原出该定时任务。

## 文件

| 文件 | 作用 |
|---|---|
| `github_ai_brief.py` | 抓取脚本。纯 Python 标准库（≥ 3.9），无需 `pip install` 任何依赖 |
| `task-config.json` | 定时任务定义（title / rrule / prompt），供机器读取 |
| `README.md` | 本文件 |

> 运行后自动生成的 `cache/`（抓取缓存）和 `github-ai-brief-*.md`（简报）不入库（见 `.gitignore`）。

## 一、本地验证（可选）

```bash
git clone <本仓库地址> github-ai-brief
cd github-ai-brief
python3 github_ai_brief.py --no-cache
```

能打印出 Markdown 简报即成功（约 1–2 分钟）。脚本按「自身所在目录」读写，所以放哪都能跑。

## 二、还原定时任务

把本仓库地址丢给 DSH（或 DeepSeek）后，按下面做即可还原：

1. 克隆并记录绝对路径：
   ```bash
   git clone <本仓库地址> github-ai-brief
   cd github-ai-brief
   SCRIPT_DIR=$(pwd)          # 记下这个路径
   ```
2. 在 DSH 里创建定时任务（`schedule_create`），参数：
   - **title**：`生成 GitHub AI 热度日报`
   - **rrule**：`DTSTART;TZID=Asia/Shanghai:20261209T100000\nRRULE:FREQ=DAILY`
     （每天 10:00 上海时区；DSH 从「创建之后的下一次 10:00」开始投递）
   - **target**：`this_session`（投到当天会话）；想每次开新会话用 `new_once`
   - **prompt**：用下面的内容（或直接读 `task-config.json` 里的 `prompt`），
     **把里面所有 `__SCRIPT_DIR__` 替换成第 1 步的 `$SCRIPT_DIR`（clone 得到的绝对路径）**。

<details>
<summary>prompt 原文（点击展开）</summary>

```text
生成今日「GitHub AI 热度简报」并发送给用户。

## 执行步骤

1. 运行抓取脚本（工作目录 `__SCRIPT_DIR__`）：

       cd __SCRIPT_DIR__ && python3 github_ai_brief.py --no-cache

   脚本会打印 Markdown 简报并落盘为 `github-ai-brief-{YYYY-MM-DD}.md`。运行约需 1-2 分钟，超时给 300 秒。

2. 检查输出完整性：四个口径应各 10 条（口径四为 7 项目 + 3 讨论）。如果某口径为空或明显缺失：
   - 脚本自带「复用上次缓存」兜底，看 stderr 有无 `[fallback]` 提示；
   - 若仍缺失，用 `web_search` 或 `web_fetch` 补 1-2 条该口径内容，不要输出空表；
   - 若 GitHub 整体不可达，直接告知用户「今日 GitHub 抓取失败 + 原因」，不要编造数据。

3. 把脚本输出的 Markdown 简报发给用户，其中每个仓库的「简介」栏翻译成简洁中文（一句话说清这个仓库是干什么的）；仓库名、链接、star/fork/语言等数字、以及末尾 `共 40 条 · 抓取时间 ...` 统计行保持原样。不要压缩成摘要，不要只给前几条。

## 输出格式（硬性约束，必须遵守）

- 回复正文就是简报本体：**第一个字符必须是 `#`**，即一级标题 `# GitHub AI 热度简报 · YYYY-MM-DD`。标题里已含日期。
- 表格列顺序保持脚本输出：`仓库` 之后紧跟 `简介`，再接 star/语言等字段。
- **每个仓库的「简介」必须是简洁中文**，一眼能看出这个仓库的作用；仓库名与链接保留英文原名。
- **禁止用三反引号围栏包裹整篇简报或其中任何章节**。不要出现三反引号加 markdown、三反引号加 md 之类的围栏写法，也不要在正文首尾加任何围栏。本次任务不需要任何代码块。
- 不要写「成功」「耗时」「查看结果」「以下是…」之类的状态或引导语，运行状态由系统自己记录，不要复述。
- 不要用缩进代码块包裹整篇简报，正文从第一个字符起就是正常 Markdown 标题/表格/列表。
- 简报末尾保留脚本自带的那行 `共 40 条 · 抓取时间 ...` 即可，不要另外追加自己的总结、落盘路径说明或客套话。

## 注意事项

- 所有 star / reactions 数字是抓取时刻快照，在简报末尾已注明，无需额外解释。
- 若某个仓库疑似误判为非 AI（名称/描述里含 AI 关键词但实际无关），可在该行后加一句括号说明，不要删行。
- 不要调用 `emit_artifact`，直接把 Markdown 文本作为回复正文即可。
```

</details>

## 三、注意事项

- 定时任务由「安装了 DSH 且处于运行状态的那台机器」触发；机器关机或退出 DSH 就不会跑。
- DSH 的定时任务不做跨设备同步，所以在哪台机器要跑，就在哪台机器上做上面的还原。
- 每天跑完会在仓库内生成 `cache/` 和 `github-ai-brief-*.md`（已 `gitignore`，不影响仓库）。