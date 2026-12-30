# DeepTutor for Antigravity

> 中文用户请直接参阅：[中文使用手册 (USER_GUIDE.zh-CN.md)](./USER_GUIDE.zh-CN.md)

A native Antigravity plugin that brings DeepTutor's **7 core teaching modes** into Antigravity
while **directly reusing DeepTutor's deterministic Python engines** over stdio MCP — with
**zero external LLM API keys required**. Antigravity's own model handles reasoning, pedagogy,
and parallel subagent orchestration; DeepTutor's Python modules own mastery gates, SM-2
scheduling, solve plans, document indexing, quote verification, and persistent study storage.

## Architecture

```text
Antigravity Host Agent (reasoning, native tools, ask_question, parallel subagents)
  ├── rules/AGENTS.md               # Lightweight 7-mode intent router + shared guardrails
  ├── skills/<mode>/SKILL.md        # 7 progressive-disclosure teaching playbooks
  └── mcp_config.json               # Launches bundled stdio MCP server
        └── server/deeptutor_mcp_server.py   (32 tools, ZERO internal LLM calls)
              ├── solve_bridge.py              → deeptutor.capabilities.solve.{tools,session}
              ├── mastery_bridge.py            → deeptutor.learning.{service,policy,storage,review_strategy}
              ├── reading_bridge.py            → deeptutor.reading.{store,service}
              ├── study_assets_bridge.py       → deeptutor.services.{memory,learning_journal,notebook}
              │                                  + deeptutor.tools.{question_bank,write_note}
              └── knowledge_research_bridge.py → deeptutor.knowledge.{manager,manifest}
                                                 + deeptutor.tools.{rag_tool,research_tools}
```

### Why no outer code orchestrator?

Antigravity already provides the main agent loop, tool execution, interactive clarification
(`ask_question`), and progressive-disclosure skill loading. Re-wrapping DeepTutor's
`ChatOrchestrator` inside Antigravity would duplicate the agent loop and require a second set
of LLM credentials. Instead, `rules/AGENTS.md` provides lightweight routing across the 7
skills, and only `deep-research` fans out into parallel subagents during literature research.

---

## Included Teaching Modes (7 Skills)

| Mode | Skill | Distilled From | Primary Tools |
| :--- | :--- | :--- | :--- |
| **Chat** | `skills/chat/SKILL.md` | `deeptutor/agents/chat/prompts/*/agentic_chat.yaml` | `memory_*`, `learning_journal_*`, `kb_search`, `notebook` |
| **Ask Questions** | `skills/ask-questions/SKILL.md` | `deeptutor/capabilities/ask_questions/prompts/*/system.md` | Antigravity `ask_question` |
| **Deep Solve** | `skills/deep-solve/SKILL.md` | `deeptutor/capabilities/solve/prompts/*/system.md` | `solve_plan`, `solve_finish_step`, `solve_replan`, `run_command` |
| **Mastery Path** | `skills/mastery-path/SKILL.md` | `deeptutor/capabilities/mastery/prompts/*/mastery_loop.yaml` | `mastery_*` (9 tools), `ask_question` |
| **Immersive Reading** | `skills/immersive-reading/SKILL.md` | `deeptutor/capabilities/reading/prompts/*/reading.yaml` | `reading_*` (6 tools) |
| **Deep Research** | `skills/deep-research/SKILL.md` | `deeptutor/agents/research/prompts/*/pipeline.yaml` | `paper_search`, `research_primary_source`, `kb_search`, parallel subagents |
| **Deep Question** | `skills/deep-question/SKILL.md` | `deeptutor/agents/question/prompts/*/pipeline.yaml` | `question_bank`, `kb_search`, `reading_*` |

---

## Exposed MCP Tools (32 Tools)

| Bridge Module | Tools | Reused DeepTutor Module |
| :--- | :--- | :--- |
| **Solve (3)** | `solve_plan`, `solve_finish_step`, `solve_replan` | `deeptutor.capabilities.solve.{tools,session}` |
| **Mastery (9)** | `mastery_paths`, `mastery_build`, `mastery_status`, `mastery_profile`, `mastery_quiz`, `mastery_grade`, `mastery_assess`, `mastery_revise`, `mastery_control` | `deeptutor.learning.*`, `deeptutor.capabilities.mastery.choices`, `deeptutor.tools.question_bank` |
| **Reading (6)** | `reading_open`, `reading_outline`, `reading_search`, `reading_read`, `reading_verify_quote`, `reading_annotate` | `deeptutor.reading.{store,service}` |
| **Study Assets (6)** | `memory_read`, `memory_write`, `learning_journal_status`, `learning_journal_update`, `question_bank`, `notebook` | `deeptutor.tools.builtin`, `deeptutor.tools.learning_journal_tools`, `deeptutor.services.notebook`, `deeptutor.tools.write_note` |
| **Knowledge, Embedding & Research (8)** | `embedding_config`, `kb_create`, `kb_add_documents`, `kb_list`, `kb_files`, `kb_search`, `paper_search`, `research_primary_source` | `deeptutor.services.config`, `deeptutor.services.embedding.config`, `deeptutor.knowledge.*`, `deeptutor.tools.{rag_tool,research_tools}` |

> **Deterministic fallback for `kb_search`**: When no embedding model is configured or an embedding
> index is unavailable, `kb_search` automatically falls back to deterministic full-text excerpt
> search over readable files inside the knowledge base and returns exact `[filename]` citations
> with `"backend": "local_text_fallback"`.

---

## Configuring Vector RAG (Google AI Studio Free Tier or Local Ollama)

1. **Set `GEMINI_API_KEY` (for Google AI Studio Free Tier)**:
   - Open Antigravity App → **Plugins → Installed → MCP Servers** → **Copy Config File Path** (or edit `~/.gemini/config/plugins/antigravity-deeptutor/mcp_config.json`) and add `"GEMINI_API_KEY": "your-key"` under `mcpServers.deeptutor.env` (or export `GEMINI_API_KEY` in your shell).
   - No plaintext key is ever saved to `model_catalog.json` — the plugin only stores `api_key_env: "GEMINI_API_KEY"`.
2. **Configure & build a knowledge base in chat**:
   - Tell Antigravity: *"Configure Embedding with Google AI Studio `gemini-embedding-001` (768 dims), then build a knowledge base named `ml_papers` from `./papers`."*
   - For 100% local offline RAG (no API key): *"Configure Embedding with local Ollama `nomic-embed-text`."*

---

## Installation & Setup

### Option 1: One-Command Install from Release Package (Recommended)

Download and unpack `antigravity-deeptutor-v0.2.0.tar.gz` (or `.zip`) from the
[GitHub Releases](https://github.com/dfzgogogo/DeepTutor/releases) page, then run:

```bash
curl -fsSLO https://github.com/dfzgogogo/DeepTutor/archive/refs/tags/antigravity-deeptutor-v0.2.0.tar.gz
tar -xzf antigravity-deeptutor-v0.2.0.tar.gz
cd DeepTutor-antigravity-deeptutor-v0.2.0
./install.sh
```

`install.sh` installs the modular DeepTutor PyPI packages (`requirements.txt`) and copies the
plugin into `~/.gemini/config/plugins/antigravity-deeptutor/`. Restart or open a new
Antigravity conversation to start using it immediately.

### Option 2: Install Directly from This Branch

```bash
git clone --branch antigravity-plugin --single-branch https://github.com/dfzgogogo/DeepTutor.git antigravity-deeptutor
cd antigravity-deeptutor
./install.sh
```

### Sharing Data with Standalone DeepTutor (`DEEPTUTOR_HOME`)

By default `mcp_config.json` passes `DEEPTUTOR_HOME: "${PLUGIN_DATA}"`. If `${PLUGIN_DATA}` is
unset or unexpanded, `server/runtime.py` falls back to `~/.deeptutor`. To share knowledge bases,
memory, journals, mastery paths, notebooks, and question bank data with an existing standalone
DeepTutor installation, point `DEEPTUTOR_HOME` to the same directory.

---

## Verification

```bash
# List all 32 registered MCP tools
python3 server/deeptutor_mcp_server.py --list-tools

# Run unit + end-to-end stdio MCP tests
pytest tests/test_antigravity_deeptutor.py -v
```

Note: Audio/video generation capabilities (`math_animator`, `video_lesson`, `audio_overview`)
and `visualize` are intentionally excluded from this lightweight plugin to keep dependencies small.
