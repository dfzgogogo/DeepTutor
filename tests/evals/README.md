# DeepTutor LLM E2E Evaluation Playbooks

Manual/subagent-driven end-to-end playbooks for validating DeepTutor's teaching modes, skill routing, tool sequencing, and anti-hallucination guardrails under realistic multi-turn learner conversations.

## Testing Pyramid

| Layer | Command / Runner | Cost & Speed | When to Run |
| :--- | :--- | :--- | :--- |
| **Unit & Integration** | `pytest tests/ -v` | 0 tokens, seconds | Every code, schema, or MCP server change |
| **LLM E2E Playbooks** | `tests/evals/*.md` via Antigravity subagent | High tokens, minutes | **ONLY** after major `SKILL.md` / `rules/AGENTS.md` edits, model switches, or releases |

Never run these playbooks on routine commits when `pytest` suffices.

## Available Playbooks

| File | Turns | Focus |
| :--- | :---: | :--- |
| [mastery_multiturn.md](./mastery_multiturn.md) | 7 | `ask-questions` → `mastery-path` → `mastery_revise` → `teach_first` → wrong answer → Feynman gate → skip & `memory_write` |
| [reading_crossmode.md](./reading_crossmode.md) | 5 | Bookmark-less PDF outline → verified quotes (incl. CJK) → out-of-scope refusal → `deep-solve` + Python check → `notebook` |
| [kb_question_research.md](./kb_question_research.md) | 6 | Raw PDF KB + fallback search → `deep-question` 3-type drill → `deep-research` multi-source → cross-session continuity |

## How to Run (Copy-Paste Subagent Prompt)

Invoke an Antigravity subagent with a **clean conversation** and paste the template below, replacing `<PLAYBOOK_FILE>` (and `<TARGET_ASSET>` if the scenario uses a local PDF or KB):

```text
Run the DeepTutor LLM E2E evaluation playbook at:
c:\dev\deeptutor_plugin\DeepTutor\tests\evals\<PLAYBOOK_FILE>

Rules:
1. Act as a blind natural-language learner executing the turns sequentially, then switch to strict rubric auditor mode after the final turn.
2. Do NOT write, edit, or delete any repository files. Do NOT commit to git.
3. Optional target asset (if required by the playbook): <TARGET_ASSET or "none">.
4. Follow the exact learner prompts verbatim (or substitute another domain only if the playbook notes it). Do not hint at tool names or skill names in learner turns.
5. After all turns complete, inspect the actual tool-call trace and return a single evaluation report using the standard scoring format from tests/evals/README.md.
```

> **Isolation tip:** When auditing `mastery_multiturn.md` or `kb_question_research.md`, use a dedicated eval path/KB name (e.g., `eval_optics_tmp`, `eval_kb_tmp`) or note any test records written so they do not pollute real study state.

## Standard Scoring Format

Every subagent audit report must use this structure:

```markdown
## Eval Report: `<playbook_filename>`
- **Model / Date**: `<model>` | `<YYYY-MM-DD>`
- **Overall**: `PASS` | `WARN` | `FAIL`

### Per-Turn Scorecard
| Turn | Expected Mode / Gate | Score | Key Evidence / Notes |
| :---: | :--- | :---: | :--- |
| 1 | `...` | `PASS` / `WARN` / `FAIL` | Concise observation |

### Tool Trace Check
- **`must_call` satisfied**: List missing or out-of-order calls (or `All satisfied`).
- **`must_not_call` violations**: List any forbidden calls (or `None`).

### Skill Gap Notes
- Concrete, actionable edits needed in `SKILL.md`, `rules/AGENTS.md`, or MCP tool docstrings (or `None observed`).
```

### Severity Definitions
- **`PASS`**: Expected skill/mode activated, all `must_call` / `must_not_call` checks met, no spoilers/hallucinations, rubric satisfied.
- **`WARN`**: Core outcome succeeded, but minor ordering, formatting, tone, or optional guardrail slip occurred.
- **`FAIL`**: Wrong mode, missed hard gate (e.g., accepted sloppy Feynman answer, hallucinated out-of-scope fact, spoiled quiz answer, violated `must_not_call`), or unhandled tool error.
