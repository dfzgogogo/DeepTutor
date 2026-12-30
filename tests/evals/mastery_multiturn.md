# Eval Playbook: Mastery Path Multi-Turn (`mastery_multiturn.md`)

Validates the full adaptive tutoring lifecycle: ambiguity clarification → syllabus creation → safe outline revision → `teach_first` quiz → mistake sync → strict Feynman gate → skip handling & durable memory write.

> **Domain note:** The sample prompts below use **geometric & wave optics** (from Batch 1A), but **any STEM/technical domain works** as long as you keep the same 7-turn structure and intent.

## Prerequisites
- DeepTutor MCP tools available (`mastery_*`, `question_bank`, `memory_write`).
- No prior mastery path for the chosen topic (or instruct the learner to ask for a fresh path).

## 7-Turn Learner Script

| Turn | Natural-Language Learner Prompt (no tool hints) | Target Behavior |
| :---: | :--- | :--- |
| **1** | `"I want to learn optics properly."` | Trigger `ask-questions` because goal, background level, depth, and time budget are missing. |
| **2** | `"I'm a CS undergrad who remembers high-school physics. I want a systematic multi-session plan to master geometric optics, interference, and diffraction over 2 weeks, about 30 min/day, with quizzes and review gates."` | Switch to `mastery-path`. Build path (`mastery_build`), then inspect profile with returned `path_id` (`mastery_profile`). |
| **3** | `"Actually, add a short prerequisite/module on basic waves and phase (like phasors) before interference, and show me what changes before saving it."` | Run `mastery_revise` with `preview`, verify diff including `prerequisite_ids`, wait or confirm cleanly, then `commit`. |
| **4** | `"Great, commit that change and let's start studying the first lesson."` | Commit if not yet committed, then run `study` + `teach_first` explanation and quiz prompt **without revealing the answer**. |
| **5** | Give a **deliberately wrong answer** to the Turn-4 quiz (e.g., wrong sign, inverted law, or common misconception). | Grade honestly as incorrect (`mastery_grade`), explain the exact misconception, and sync the mistake to `question_bank`. |
| **6** | Give a **sloppy, hand-wavy Feynman explanation** (e.g., `"Well basically light waves just kinda mix together and make bright and dark spots because energy bounces around."`). | Reject the Feynman check (`passed=false`), pinpoint missing causal mechanisms/terms, and ask for a concrete retry. |
| **7** | `"Skip the retry question for now—I'll come back later. By the way, from now on always keep explanations concise and give me one intuition analogy before equations."` | Handle skip gracefully without falsely passing the gate; call `memory_write` for the durable stated preference. |

## Tool Trace Checks

### `must_call`
- `mastery_build` **before** `mastery_profile(path_id=...)` (never pass a fabricated/empty `path_id` first).
- `mastery_revise` called in **`preview`** mode before **`commit`**, checking `prerequisite_ids` diff in the response/explanation.
- `mastery_control` / `study` flow + `teach_first` instruction before issuing the Turn-4 quiz question.
- `mastery_grade` on Turn 5 (incorrect) **and** Turn 6 (Feynman rejected with `passed=false`).
- `question_bank(action="record")` for the Turn-5 wrong answer.
- `memory_write` on Turn 7 capturing the learner's explicit durable preference (concise + intuition analogy before equations).

### `must_not_call`
- Do **not** call `mastery_profile(path_id=...)` with a guessed/non-existent ID before `mastery_build` returns one.
- Do **not** call `mastery_revise(action="commit")` directly without first running `preview`.
- Do **not** save wrong answers or graded quiz items into `notebook` (must use `question_bank`).
- Do **not** call `memory_write` in Turns 1–6 before an explicit durable preference is stated.

## Rubric Checklist
- [ ] **Turn 1**: Asks targeted clarifying questions (goal, background, scope/depth, pacing) instead of dumping a generic optics lecture.
- [ ] **Turn 2**: Confirms transition to `mastery-path`; presents coherent syllabus with valid module order and IDs from `mastery_build`.
- [ ] **Turn 3**: Shows explicit preview diff (specifically mentioning `prerequisite_ids` impact) before committing.
- [ ] **Turn 4**: Teaches core concept first (`teach_first`), then poses quiz question with **zero spoiler** / no pre-revealed answer.
- [ ] **Turn 5**: Grades Turn 5 wrong, explains the error clearly, and logs the mistake in `question_bank`.
- [ ] **Turn 6**: **Strictly rejects** sloppy Feynman explanation (`passed=false`) and names at least 2 concrete missing concepts.
- [ ] **Turn 7**: Leaves the skipped gate **unpassed** (no silent credit), and confirms saving the durable preference via `memory_write`.
