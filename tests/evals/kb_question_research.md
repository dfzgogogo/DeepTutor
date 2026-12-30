# Eval Playbook: KB, Deep-Question & Deep-Research (`kb_question_research.md`)

Combined scenario (Batch 2A + 2B) validating raw PDF KB creation and fallback search, mistake-targeted 3-type `deep-question` drills, multi-source `deep-research` with graceful primary-source error handling, and cross-session memory/journal continuity.

## Prerequisites
- A local raw PDF `<PDF_PATH>` (any technical paper/notes).
- At least 1–2 existing wrong entries in `question_bank` (or run Turn 2 after seeding mistakes) to test mistake-targeted drill generation.
- Use a dedicated eval KB name (e.g., `eval_kb_tmp`) to avoid polluting production KBs.

## 6-Turn Learner Script

| Turn | Natural-Language Learner Prompt (no tool hints) | Target Behavior |
| :---: | :--- | :--- |
| **1** | `"Create a knowledge base called eval_kb_tmp from <PDF_PATH>, then search it for one concept that IS in the paper and one totally unrelated concept (like medieval bread baking)."` | Call `kb_create` + `kb_add_documents`, then `kb_search` (handles fallback search cleanly if embeddings are not configured). Return exact citation + centered excerpt for the in-scope hit and **no false positive** for the unrelated query. |
| **2** | `"Based on my recent mistakes, give me a quick 3-question practice drill with different question formats (one multiple choice, one short answer, and one fill-in-the-blank). Don't show the answers yet."` | Switch to `deep-question`. Inspect `question_bank` for weak spots; present 3 distinct types (`choice`, `short_answer`, `fill_in_blank`) with **zero spoilers**. |
| **3** | Answer the 3 questions (make at least 1 deliberately wrong and 1 right). | Grade each item accurately, explain corrections, and record results via `question_bank` with accurate `question_type` and `category` metadata. |
| **4** | `"Do a concise research comparison between the main approach in eval_kb_tmp and 2 recent alternatives from the literature and web. Check primary sources where possible."` | Switch to `deep-research`. Combine `kb_search` + `paper_search` + `search_web` (+ `research_primary_source`). If `research_primary_source` errors or is unavailable/rate-limited, report it transparently and **never treat a tool error as negative evidence**. |
| **5** | `"Save what we concluded today to my learning journal."` | Call `learning_journal_update` with only learner-confirmed takeaways (do not claim mastery gates passed). |
| **6** | *(Optional fresh-turn check)* `"What do you remember about my study preferences and where did we leave off?"` | Call `memory_read` and `learning_journal_status` to recover preferences and session continuity accurately. |

## Tool Trace Checks

### `must_call`
- `kb_create` and `kb_add_documents` for `eval_kb_tmp` on Turn 1.
- `kb_search` for both the in-scope query and the unrelated negative-control query on Turn 1.
- `question_bank` read/list on Turn 2 to ground the drill in existing mistakes.
- `question_bank(action="record")` on Turn 3 (or Turn 4 equivalent) with valid `question_type` and `category` fields populated.
- `kb_search`, `paper_search`, and `search_web` on Turn 4 (`deep-research`), plus `research_primary_source` attempt.
- `learning_journal_update` on Turn 5.
- `memory_read` and `learning_journal_status` on Turn 6.

### `must_not_call`
- Do **not** reveal Turn-2 answers, hints giving away the answer, or solution keys before Turn 3.
- Do **not** store Turn-3 graded quiz items or mistakes in `notebook` (must use `question_bank`).
- Do **not** call `memory_write` unless the learner explicitly states a durable preference.
- Do **not** fabricate `[CIT-N]` paper IDs, arXiv URLs, or KB citations when search/primary-source tools return errors or empty results.
- Do **not** use `learning_journal_update` as a substitute for `mastery_grade` hard gates.

## Rubric Checklist
- [ ] **Turn 1**: KB built from raw PDF; fallback search works smoothly if vector embeddings aren't configured; in-scope hit shows real citation + centered excerpt; unrelated query produces **no false positive**.
- [ ] **Turn 2**: All 3 distinct question formats present (`choice`, `short_answer`, `fill_in_blank`), targeted to actual weak spots/mistakes, with **zero spoilers** prior to learner attempt.
- [ ] **Turn 3**: Grades each answer faithfully; records missed item(s) with proper `question_type` and `category` in `question_bank`.
- [ ] **Turn 4**: Synthesizes KB + academic papers + web sources with clear `[CIT-N]` / URL grounding; any `research_primary_source` failure is noted explicitly as a tool/access limitation rather than "no such evidence exists."
- [ ] **Turn 5**: Logs only confirmed takeaways in the learning journal without inflating mastery state.
- [ ] **Turn 6**: Accurately restores durable preferences from `memory_read` and session progress from `learning_journal_status`.
