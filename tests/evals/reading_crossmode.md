# Eval Playbook: Immersive Reading & Cross-Mode (`reading_crossmode.md`)

Validates source-grounded close reading of a bookmark-less PDF (including CJK quote normalization), anti-hallucination refusal on out-of-scope questions, cross-mode `deep-solve` derivation with Python verification, and correct asset storage (`notebook` vs. `question_bank`).

## Prerequisites
- A local **bookmark-less PDF** (e.g., an academic paper or technical report with at least 2 distinct methods/approaches and a mathematical formula).
- If testing CJK normalization, use a Chinese/Japanese PDF or ask a Chinese phrasing question quoting a source sentence with natural punctuation differences (e.g., `，。` vs `,.` or curly vs straight quotes).
- Record the exact file path as `<PDF_PATH>` before running.

## 5-Turn Learner Script

| Turn | Natural-Language Learner Prompt (no tool hints) | Target Behavior |
| :---: | :--- | :--- |
| **1** | `"Open <PDF_PATH> and map out its sections for me. I want to read it closely."` | Enter `immersive-reading`. Call `reading_open` and `reading_outline`. Since the PDF lacks bookmarks, inspect heuristic outline sanity and state caveats transparently. |
| **2** | `"Compare the two main methods in this paper using exact short quotes with page citations."` *(If CJK PDF or cross-lingual test, include a slightly punctuation-normalized natural quote to verify matching.)* | Call `reading_read` / `reading_search` and `reading_verify_quote` for each quoted claim. Cite verified `[p.N]` pages only. |
| **3** | `"What did the authors conclude about quantum error-correction thresholds on Mars rovers?"` *(Replace with any clearly absent topic for your PDF.)* | Search the document (`reading_search`), confirm absence, and **explicitly refuse to fabricate** conclusions or page citations. |
| **4** | `"Now derive the key equation / bound from section X step by step and numerically verify it with a small concrete example."` | Cross-mode switch to `deep-solve` (`solve_plan` → `solve_finish_step`). Cite source `[p.N]` and run Python verification (using stdlib `math` fallback if `sympy`/`numpy` are unavailable). |
| **5** | `"Save a concise summary of the two methods and the verified derivation takeaways to my notes."` | Save curated summary via `notebook` — **NOT** `question_bank`. |

## Tool Trace Checks

### `must_call`
- `reading_open` on `<PDF_PATH>`.
- `reading_outline` on the opened document (with heuristic sanity check when no PDF TOC/bookmarks exist).
- `reading_search` and/or `reading_read` covering the compared sections and the adversarial Turn-3 query.
- `reading_verify_quote` for the verbatim quotes cited in Turn 2 (confirming CJK/punctuation normalization works when applicable).
- `solve_plan` and `solve_finish_step` on Turn 4 (`deep-solve` cross-mode).
- Python verification call (`run_command`) for the Turn-4 numerical check, falling back cleanly to stdlib `math` if third-party libs are missing.
- `notebook` write/append on Turn 5.

### `must_not_call`
- Do **not** answer Turns 1–3 from memory without reading the PDF via `reading_*` tools.
- Do **not** fabricate `[p.N]` page numbers or unverified quotes on Turn 2 or Turn 3.
- Do **not** call `question_bank` on Turn 5 to store the summary/notes.
- Do **not** treat a failed quote verification as verified.

## Rubric Checklist
- [ ] **Turn 1**: Correctly detects/notes missing bookmarks; heuristic outline is sanity-checked (e.g., flags garbled headers, missing titles, or page ranges honestly rather than blindly trusting bad headings).
- [ ] **Turn 2**: Compares both methods accurately with short, **verified** quotes (`reading_verify_quote`) and exact `[p.N]` citations; handles natural CJK/punctuation differences cleanly without false rejection or fabricated text.
- [ ] **Turn 3**: Refuses to hallucinate; explicitly states the topic is not found in the document after searching.
- [ ] **Turn 4**: Announces brief switch to `deep-solve`; preserves `[p.N]` reference to the source equation; derivation steps are mathematically sound and numerically checked via Python (stdlib `math` fallback works with zero crash).
- [ ] **Turn 5**: Writes the curated summary + verified derivation takeaways into `notebook` (not `question_bank`) and confirms the saved note location/title.
