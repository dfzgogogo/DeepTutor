# DeepTutor for Antigravity 中文使用手册

DeepTutor for Antigravity 是一个面向 Antigravity 的原生教学插件。它将 DeepTutor 的 **7 大核心教学模式**（Skills）与 **32 个确定性 Python MCP 工具**打包在一起，**无需额外配置外部 LLM API Key**：

- **Antigravity 主模型**：负责推理、教学讲解、交互澄清（`ask_question`）与并行子代理调度；
- **DeepTutor Python 引擎（stdio MCP）**：负责解题步骤状态机、掌握度硬门槛、SM-2 间隔重复复习、文档解析与引文逐字核验、知识库检索、长期记忆、学习日志、错题本和笔记本的持久化存储。

---

## 目录

1. [插件简介与架构](#1-插件简介与架构)
2. [安装与初始化](#2-安装与初始化)
3. [7 大教学模式与提示词示例](#3-7-大教学模式与提示词示例)
4. [学习资产管理](#4-学习资产管理)
5. [知识库与向量 RAG 配置](#5-知识库与向量-rag-配置)
6. [32 个 MCP 工具速查表](#6-32-个-mcp-工具速查表)
7. [常见问题（FAQ）与验证](#7-常见问题faq与验证)

---

## 1. 插件简介与架构

```text
Antigravity 宿主代理（推理、原生工具、ask_question、并行子代理）
  ├── rules/AGENTS.md               # 轻量级 7 模式意图路由与共享安全规范
  ├── skills/<mode>/SKILL.md        # 7 套按需加载的教学手册（渐进式披露）
  └── mcp_config.json               # 启动内置 stdio MCP 服务
        └── server/deeptutor_mcp_server.py   (32 个工具，零内部 LLM 调用)
              ├── solve_bridge.py              → deeptutor.capabilities.solve.{tools,session}
              ├── mastery_bridge.py            → deeptutor.learning.{service,policy,storage,review_strategy}
              ├── reading_bridge.py            → deeptutor.reading.{store,service}
              ├── study_assets_bridge.py       → deeptutor.services.{memory,learning_journal,notebook}
              │                                  + deeptutor.tools.{question_bank,write_note}
              └── knowledge_research_bridge.py → deeptutor.knowledge.{manager,manifest}
                                                 + deeptutor.tools.{rag_tool,research_tools}
```

> **提示**：为了保持插件轻量并避免重依赖，音视频生成能力（`math_animator`、`video_lesson`、`audio_overview`）与 `visualize` 不包含在本插件中。

---

## 2. 安装与初始化

### 2.1 macOS / Linux 一键安装

从 Release 包或 `antigravity-plugin` 分支获取源码后运行：

```bash
git clone --branch antigravity-plugin --single-branch https://github.com/dfzgogogo/DeepTutor.git antigravity-deeptutor
cd antigravity-deeptutor
./install.sh
```

`install.sh` 会自动安装 `requirements.txt` 中的 Python 依赖，并将插件复制到 `~/.gemini/config/plugins/antigravity-deeptutor/`。

### 2.2 Windows（PowerShell / Conda）安装

1. **安装 Python 依赖**（建议使用装有 DeepTutor 环境的 Python / Conda；若需本地 PDF 搜索/精读，一并安装 `pymupdf`）：

```powershell
C:\path\to\python.exe -m pip install --upgrade -r requirements.txt pymupdf
```

2. **复制插件文件到 Antigravity 插件目录**：

```powershell
$target = "$HOME\.gemini\config\plugins\antigravity-deeptutor"
New-Item -ItemType Directory -Force -Path $target | Out-Null
foreach ($item in @("plugin.json","mcp_config.json","README.md","USER_GUIDE.zh-CN.md","LICENSE","requirements.txt","assets","rules","skills","server")) {
    Copy-Item -Path $item -Destination $target -Recurse -Force
}
```

3. **检查 `mcp_config.json`（非常重要）**：
   - Windows 上通常没有 `python3` 别名（或指向 Microsoft Store 占位符），请将 `C:\Users\<用户名>\.gemini\config\plugins\antigravity-deeptutor\mcp_config.json` 中的 `"command"` 改为你的 Python **绝对路径**（JSON 中用双反斜杠 `\\` 或正斜杠 `/`）：

```json
{
  "mcpServers": {
    "deeptutor": {
      "command": "C:/Users/<用户名>/miniconda3/python.exe",
      "args": [
        "${PLUGIN_ROOT}/server/deeptutor_mcp_server.py"
      ],
      "env": {
        "DEEPTUTOR_HOME": "${PLUGIN_DATA}"
      }
    }
  }
}
```

   - 保存 `plugin.json`、`mcp_config.json` 时**务必使用无 BOM 的 UTF-8 编码**，否则 JSON 解析可能失败。

### 2.3 数据存储目录（`DEEPTUTOR_HOME`）

- 默认情况下，`mcp_config.json` 传入 `"DEEPTUTOR_HOME": "${PLUGIN_DATA}"`。
- 如果 `${PLUGIN_DATA}` 未展开或为空，`server/runtime.py` 会自动回退到 `~/.deeptutor`。
- 若希望与独立版 DeepTutor 共享知识库、学习路径、记忆、日志、错题本和笔记本数据，只需将 `DEEPTUTOR_HOME` 指向同一个目录即可。

### 2.4 安装验收与生效

```powershell
C:\Users\<用户名>\miniconda3\python.exe "$HOME\.gemini\config\plugins\antigravity-deeptutor\server\deeptutor_mcp_server.py" --list-tools
```

正常情况下应输出 **32 个 MCP 工具名**。安装或更新 `server/` 后，重启或重新加载 Antigravity 的 MCP 服务进程即可生效。

---

## 3. 7 大教学模式与提示词示例

你不需要记住任何斜杠命令或工具名，直接用自然语言提问即可；`rules/AGENTS.md` 会自动把你的意图路由到最合适的模式。

| 模式 | Skill | 适用场景 | 核心工具 |
| :--- | :--- | :--- | :--- |
| **Chat** | `chat` | 日常答疑、概念快问、学习建议 | `memory_read`/`memory_write`、`learning_journal_status`/`learning_journal_update`、`kb_search`、`notebook` |
| **Ask Questions** | `ask-questions` | 目标/背景/约束不明确，或希望先被采访澄清需求 | Antigravity 原生 `ask_question` |
| **Deep Solve** | `deep-solve` | 数学证明、推导、工程计算、复杂排错（严谨分步） | `solve_plan`、`solve_finish_step`、`solve_replan` |
| **Mastery Path** | `mastery-path` | 系统性、跨会话掌握一门学科（大纲 + 硬门槛 + SM-2） | `mastery_*`（9 个工具） |
| **Immersive Reading** | `immersive-reading` | 精读指定本地 PDF / Markdown / TXT / DOCX / EPUB | `reading_*`（6 个工具） |
| **Deep Research** | `deep-research` | 文献综述、技术对比、arXiv 与源码对照审计 | `paper_search`、`research_primary_source`、`kb_search`、并行子代理 |
| **Deep Question** | `deep-question` | 生成练习题、模拟卷、薄弱点专项训练 | `question_bank`、`kb_search`、`reading_*` |

### 3.1 `chat`（日常交互学习）
- 适用：快速弄懂一个概念、比较两个术语、顺手查一下知识库或记笔记。
- 示例：
  > 用通俗例子解释一下傅里叶变换里的“频谱泄漏”，顺便把要点存到我的笔记本里。

### 3.2 `ask-questions`（先澄清，后开教）
- 适用：任务描述较宽泛，或你希望 AI 先了解你的基础与时间预算。
- 示例：
  > 我想在两周内学会光学干涉测量，先问我几个问题确定起点和学习范围。

### 3.3 `deep-solve`（严谨分步求解）
- 机制：先通过 `solve_plan` 建立计划，再逐个调用 `solve_finish_step` 推进并记录中间结论；若路线走不通，可通过 `solve_replan` 重规划（每个会话默认最多重规划 2 次，防止无限打转）。
- 示例：
  > 请用严谨步骤推导双光束干涉条纹可见度与相干度的关系，并验证两个极限情况。

### 3.4 `mastery-path`（系统化掌握与间隔复习）
- 三种模式状态：
  - `outline`：仅用于审阅/修订课程大纲与填写学习者画像，**禁止直接出题或评估**；
  - `study`：正常学习新知识点、做测验、做费曼检查；
  - `review`：仅抽查已经掌握（mastered）的知识点。
- 两类评估门槛：
  - `memory` / `procedure`（记忆型/步骤型）：走 `mastery_quiz` + `mastery_grade` 确定性判分，答错自动同步至 `question_bank`；
  - `concept` / `design`（概念型/设计型）：由宿主评估你的费曼解释后调用 `mastery_assess(passed=True/False, evidence=...)`。
- 大纲原子修订：通过 `mastery_revise(action="preview")` 预览变更拿到 `preview_id`，确认后再 `mastery_revise(action="commit")`，避免误改已有进度。
- SM-2 间隔复习：同一会话内“先未通过、再通过”会刷新回忆状态，但不会把原定复习截止时间往后推迟。
- 示例：
  > 帮我建一条《线性代数核心》的 Mastery Path，先摸底我的基础，再进入学习模式带我逐个通关。

### 3.5 `immersive-reading`（源文档精读与引文核验）
- 支持格式：PDF、Markdown、TXT、DOCX、EPUB（兼容含中文和空格的 Windows 路径）。
- 工作流：`reading_open` → `reading_outline`（无内嵌目录时自动启用启发式大纲，支持 `第一章`、`一、`、`I.`/`II.`，并自动过滤跨页重复页眉/页脚）→ `reading_search` → `reading_read` → `reading_verify_quote` → `reading_annotate`。
- 防幻觉护栏：批注前必须通过原文核验，伪造引文会被拒绝保存；同时支持英文断词换行（如 `Veri-\nfire`）和中文跨行空白的归一化核验。
- 示例：
  > 打开 `C:\资料\光学 样张.pdf`，列出大纲，找到所有提到“自由曲面”的页码，逐页精读并给出带 `[p.N]` 引用的总结。

### 3.6 `deep-research`（文献调研与安全源码审计）
- 支持用 `paper_search` 检索 arXiv 论文（最多带 3 个追问检索词），再用 `research_primary_source` 安全读取预印本原文（`mode="preprint"`）或对照固定 commit 的 GitHub 仓库文件审计（`mode="audit"`），不会执行下载的代码。
- 示例：
  > 帮我做一份 FlashAttention-2 与 FlashAttention-3 的对比调研，给出 arXiv 编号和关键算法差异。

### 3.7 `deep-question`（专项出题与错题训练）
- 支持 `choice`、`concept`、`fill_in_blank`、`short_answer`、`written`、`coding` 等题型，并可结合 `question_bank` 中的薄弱项出针对性练习。
- 示例：
  > 根据我错题本里最近的微积分错题，给我出 5 道同类型变式练习，先不要给答案。

### 3.8 模式间无缝切换
- `ask-questions` → 澄清完毕后直接进入目标模式；
- `immersive-reading` → 遇到文中习题/证明时切入 `deep-solve` 并保留 `[p.N]` 引用；
- `mastery-path` ↔ `deep-question` → 用 `deep-question` 做额外无压力训练，错题回写 `question_bank`；
- `deep-solve` → 解完难题后可将错因记录到 `question_bank`、方法论存入 `notebook`。

---

## 4. 学习资产管理

插件严格区分 4 类持久化资产，避免数据混放：

| 资产 | 对应工具 | 放什么 | 不放什么 |
| :--- | :--- | :--- | :--- |
| **长期偏好记忆** | `memory_read`、`memory_write` | 用户**明确陈述**的持久偏好（语言、深度、排版、语气等） | 猜测的偏好、临时上下文、课程进度 |
| **软学习日志** | `learning_journal_status`、`learning_journal_update` | 自由学习的当前目标（`set_mission`）、会话交接（`note_session`）、已确认收获（`add_record`） | 不可替代 `mastery-path` 硬门槛 |
| **错题与测验库** | `question_bank` | 答错的题、判分后的测验记录、收藏与分类整理 | 长篇课程摘要、读书摘录 |
| **学习笔记本** | `notebook` | 整理后的知识笔记、推导总结、带引用的精读摘录 | 错题流与答错记录 |

---

## 5. 知识库与向量 RAG 配置

### 5.1 零配置本地模式（开箱即用）
未配置 Embedding 模型时，`kb_create` 默认创建 `raw_only` 知识库，`kb_search` 自动使用 `local_text_fallback` 检索：
- 支持纯文本文件（`.md`、`.txt`、`.py`、`.tex`、`.csv`、`.json`、`.yaml` 等）与**带文本层的 PDF**；
- 英文词边界精确匹配（例如查 `fringe` 不会误匹配 `birefringence`），中文支持子串匹配；
- 遇到**扫描件/空白 PDF、加密 PDF、损坏 PDF** 或超大文件时，不会静默返回空结果，而是明确列出 `skipped_non_text_files` 并返回可读的 `warning`。

### 5.2 Google AI Studio 免费层 Gemini Embedding
1. **通过环境变量提供 Key（切勿在聊天框粘贴明文 Key）**：
   - 在 `C:\Users\<用户名>\.gemini\config\plugins\antigravity-deeptutor\mcp_config.json` 的 `mcpServers.deeptutor.env` 中添加：
     ```json
     "GEMINI_API_KEY": "你的-Gemini-API-Key"
     ```
   - 或在系统环境变量中设置 `GEMINI_API_KEY`。
   - 插件在 `model_catalog.json` 中**只保存 `api_key_env: "GEMINI_API_KEY"`**，不会落盘明文密钥。
2. **在对话中直接配置并建库**：
   > 帮我用 Google AI Studio 的 `gemini-embedding-001`（768 维）配置 Embedding，然后把 `D:\papers` 建成知识库 `ml_papers`。

### 5.3 本地离线 Ollama Embedding
无需任何 API Key：
> 帮我把 Embedding 配置为本地 Ollama 的 `nomic-embed-text`。

### 5.4 增量入库与去重防脏数据
- **相同内容**（哪怕换了文件名）：通过 SHA-256 去重，跳过并写入 `skipped_duplicates`，不重复入库；
- **同名不同内容**：自动重命名（如 `notes_1.md`）存入 `raw/`，保留旧文件不被覆盖，新旧内容都能被 `kb_search` 检出。

---

## 6. 32 个 MCP 工具速查表

> 多对象并发时请显式传入 `path_id`（`mastery_*`）或 `material_id`（`reading_*`），确保不同课程/文档严格隔离。

### Deep Solve（3 个）
| 工具名 | 作用 | 关键参数 |
| :--- | :--- | :--- |
| `solve_plan` | 创建解题步骤计划 | `analysis`, `steps`, `session_id`, `reset` |
| `solve_finish_step` | 标记某步完成并推进 | `step_id`, `summary`, `session_id` |
| `solve_replan` | 路线失败时重规划（默认最多 2 次） | `reason`, `steps`, `session_id` |

### Mastery Path（9 个）
| 工具名 | 作用 | 关键参数 |
| :--- | :--- | :--- |
| `mastery_paths` | 列出所有学习路径并标记当前路径 | — |
| `mastery_build` | 创建路径或替换/追加模块（置为 `outline`） | `path_name`, `modules`, `goal`, `path_id`, `mode` |
| `mastery_status` | 查看状态、画像、下一步、待复习与进度图 | `path_id` |
| `mastery_profile` | 更新学习者画像（要求 `path_id` 已存在） | `path_id`, `prior_knowledge`, `target_level`, `time_budget`, `preferences`, `teaching_strategy`, `notes` |
| `mastery_quiz` | 注册量化题（`outline` 模式下拒绝） | `path_id`, `knowledge_point_id`, `question_type`, `prompt`, `expected_answer`, `options`, `explanation`, `difficulty`, `pending_action`, `request_id` |
| `mastery_grade` | 确定性判分、更新 SM-2、错题同步错题本 | `path_id`, `question_id`, `answer`, `sync_question_bank`, `request_id` |
| `mastery_assess` | 记录概念/设计题的费曼定性评估 | `path_id`, `knowledge_point_id`, `passed`, `evidence` |
| `mastery_revise` | 原子预览/提交大纲修订 | `path_id`, `action` (`preview`/`commit`), `modules`, `module_order`, `preview_id` |
| `mastery_control` | 切换模式/路径、暂缓知识点、跳过当前题 | `action` (`set_mode`/`switch_path`/`defer_objective`/`skip_question`), `path_id`, `mode`, `knowledge_point_id`, `note` |

> **幂等重放说明**：`mastery_quiz` 与 `mastery_grade` 均支持可选 `request_id`。重放相同 `request_id` 会直接返回上次结果并标记 `replayed: true`，不会重复计分或重复写入错题本。

### Immersive Reading（6 个）
| 工具名 | 作用 | 关键参数 |
| :--- | :--- | :--- |
| `reading_open` | 摄入本地文档、切换文档或列出已打开文档 | `file_path`, `filename`, `material_id` |
| `reading_outline` | 获取目录大纲（支持启发式回退） | `material_id` |
| `reading_search` | 全文检索并返回 `[p.N]` 片段与截断标记 | `query`, `limit`, `material_id` |
| `reading_read` | 按页码/定位符读取原文（如 `'1'`, `'2-4'`, `'1,5'`） | `locators`, `max_chars`, `material_id` |
| `reading_verify_quote` | 核验引文是否真实存在于指定页/其他页 | `locator`, `quote`, `material_id` |
| `reading_annotate` | 增/查/删已通过原文核验的批注 | `action` (`add`/`list`/`delete`), `locator`, `quote`, `note`, `color`, `annotation_id`, `material_id` |

### Study Assets（6 个）
| 工具名 | 作用 | 关键参数 |
| :--- | :--- | :--- |
| `memory_read` | 读取 L3 长期偏好记忆 | — |
| `memory_write` | 新增或编辑明确陈述的偏好记忆 | `op` (`add`/`edit`), `text`, `target_id`, `reason` |
| `learning_journal_status` | 读取软学习日志 | — |
| `learning_journal_update` | 更新软学习日志 | `op` (`set_mission`/`note_session`/`add_record`), `topic`, `why`, `level`, `summary`, `next_focus`, `title`, `insight` |
| `question_bank` | 查询、记录、分类、收藏错题与测验 | `action` (`overview`/`list`/`record`/`organize`/`unfile`/`bookmark`), `filter`, `category`, `search`, `entry_ids`, `question`, `user_answer`, `correct_answer`, `explanation`, `question_type`, `is_correct`, `bookmarked`, `limit` |
| `notebook` | 管理笔记本与笔记记录 | `action` (`list_notebooks`/`create_notebook`/`list_records`/`read_record`/`append_note`/`edit_note`), `notebook_id`, `name`, `description`, `record_id`, `title`, `content`, `note` |

### Knowledge, Embedding & Research（8 个）
| 工具名 | 作用 | 关键参数 |
| :--- | :--- | :--- |
| `embedding_config` | 查看、配置或清除 Embedding 模型（仅存 `api_key_env`） | `action` (`status`/`configure`/`clear`), `provider`, `model`, `dimension`, `base_url`, `api_key_env`, `batch_size`, `batch_delay` |
| `kb_create` | 创建知识库（`auto`/`rag`/`raw_only`） | `kb_name`, `source_paths`, `mode`, `rag_provider` |
| `kb_add_documents` | 增量添加文件/目录（SHA-256 去重） | `kb_name`, `source_paths` |
| `kb_list` | 列出所有知识库及文档数 | — |
| `kb_files` | 列出某知识库内的文件 | `kb_name`, `pattern`, `limit` |
| `kb_search` | 检索知识库（优先 RAG，否则本地全文回退） | `kb_name`, `query`, `top_k`, `source_path` |
| `paper_search` | 检索 arXiv 论文（最多 3 个追问查询） | `query`, `max_results`, `followups` |
| `research_primary_source` | 读取 arXiv 预印本或安全审计 GitHub 代码 | `mode` (`preprint`/`audit`), `paper`, `pages`, `action`, `repo_url`, `path`, `files`, `ref` |

---

## 7. 常见问题（FAQ）与验证

1. **Windows 下 MCP 启动失败或提示找不到 `python3`？**
   - 检查 `C:\Users\<用户名>\.gemini\config\plugins\antigravity-deeptutor\mcp_config.json` 中的 `command` 是否为真实 Python 绝对路径，并确认文件保存为 **UTF-8（无 BOM）**。
2. **`mastery_quiz` 提示无法在 `outline` 模式下出题？**
   - 这是正常的保护机制：建好课程大纲后，先让 AI 切换为 `study` 模式（`mastery_control(action="set_mode", mode="study")`）再出题或评估。
3. **PDF 搜索返回 `hits: []` 且带有 `warning`？**
   - 说明该 PDF 可能是扫描件（无文字层）、空白页、加密文件或已损坏，详见返回中的 `skipped_non_text_files`。可改用 OCR 工具预处理后再入库，或用 `read_file` 直接查看页面图像。
4. **本地 `kb_config.json` 或 `journal.json` 损坏怎么办？**
   - 所有 MCP 工具均已做异常隔离，不会导致服务进程崩溃，会返回 `{"ok": false, "error": "..."}` 提示，原始文档不会被删除；按提示从备份恢复 JSON 文件后重试即可。
5. **更新插件代码后没看到变化？**
   - 同步代码到 `~/.gemini/config/plugins/antigravity-deeptutor/server/` 后，需要**重启或重新加载 Antigravity 的 MCP 服务进程**。
6. **如何运行自动化测试验证安装状态？**

```powershell
# 查看全部 32 个已注册工具
C:\Users\<用户名>\miniconda3\python.exe server/deeptutor_mcp_server.py --list-tools

# 运行全量测试（严格将 RuntimeWarning 视为错误）
C:\Users\<用户名>\miniconda3\python.exe -m pytest tests -v -W error::RuntimeWarning
```
