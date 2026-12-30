# DeepTutor for Antigravity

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
        └── server/deeptutor_mcp_server.py   (29 tools, ZERO internal LLM calls)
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

## Exposed MCP Tools (29 Tools)

| Bridge Module | Tools | Reused DeepTutor Module |
| :--- | :--- | :--- |
| **Solve (3)** | `solve_plan`, `solve_finish_step`, `solve_replan` | `deeptutor.capabilities.solve.{tools,session}` |
| **Mastery (9)** | `mastery_paths`, `mastery_build`, `mastery_status`, `mastery_profile`, `mastery_quiz`, `mastery_grade`, `mastery_assess`, `mastery_revise`, `mastery_control` | `deeptutor.learning.*`, `deeptutor.capabilities.mastery.choices`, `deeptutor.tools.question_bank` |
| **Reading (6)** | `reading_open`, `reading_outline`, `reading_search`, `reading_read`, `reading_verify_quote`, `reading_annotate` | `deeptutor.reading.{store,service}` |
| **Study Assets (6)** | `memory_read`, `memory_write`, `learning_journal_status`, `learning_journal_update`, `question_bank`, `notebook` | `deeptutor.tools.builtin`, `deeptutor.tools.learning_journal_tools`, `deeptutor.services.notebook`, `deeptutor.tools.write_note` |
| **Knowledge & Research (5)** | `kb_list`, `kb_files`, `kb_search`, `paper_search`, `research_primary_source` | `deeptutor.knowledge.{manager,manifest}`, `deeptutor.tools.rag_tool` (with local full-text fallback), `deeptutor.tools.research_tools` |

> **Deterministic fallback for `kb_search`**: When optional vector RAG dependencies or an embedding
> index are not configured, `kb_search` automatically falls back to deterministic full-text
> excerpt search over readable files inside the knowledge base and returns exact `[filename]`
> citations with `"backend": "local_text_fallback"`.

---

## Installation & Setup

### Option 1: One-Command Install from Release Package (Recommended)

Download and unpack `antigravity-deeptutor-0.1.0.tar.gz` (or `.zip`) from the
[GitHub Releases](https://github.com/dfzgogogo/DeepTutor/releases) page, then run:

```bash
tar -xzf antigravity-deeptutor-0.1.0.tar.gz
cd antigravity-deeptutor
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
# List all 29 registered MCP tools
python3 server/deeptutor_mcp_server.py --list-tools

# Run unit + end-to-end stdio MCP tests
pytest tests/test_antigravity_deeptutor.py -v
```

Note: Audio/video generation capabilities (`math_animator`, `video_lesson`, `audio_overview`)
and `visualize` are intentionally excluded from this lightweight plugin to keep dependencies small.
