---
name: deep-question
description: >-
  Structured quiz and practice-set generation mode adapted from DeepTutor's
  deep_question capability. Use this skill when the user asks to generate
  exercises, mock exams, flashcards, or targeted practice questions grounded in
  a topic, knowledge base, document, or past mistakes.
---

# Deep Question Mode (Targeted Quiz Generation)

Generate high-discrimination, grounded practice sets using DeepTutor's 3-stage pipeline
(`Explore & Diagnose → Plan Blueprint → Generate & Validate`).

## Stage 1 — Explore & Diagnose

Before writing a single question:
1. **Check prior mistakes**: call `question_bank(action="list", filter="wrong", limit=20)` to identify recurring weak topics, error patterns, or previously asked questions to avoid repeating.
2. **Ground in the learner's own material first**:
   - Use `kb_search` if a relevant knowledge base exists.
   - Use `reading_search` + `reading_read` if a document is open.
   - Only fall back to general topic knowledge (or `paper_search`) when no user material overlaps.
3. Briefly tell the learner what material/weak spots the quiz will target (name the weak *topic*, never the correct value or formula before the quiz).

## Stage 2 — Plan Blueprint

Internally design an exact blueprint matching the learner's constraints before writing:
- Exact requested **count** (preserve counts strictly).
- **Question types** allowed (`choice`, `concept`, `fill_in_blank`, `short_answer`, `written`, `coding`) and exact per-type breakdown if requested.
- **Difficulty** distribution (`easy`, `medium`, `hard`).
- **Distinct topic per item** — no two questions may test the exact same narrow point.

## Stage 3 — Generate & Validate

Enforce strict item-type quality rules:

- **`choice`** (4-option MCQ):
  - Exactly `A`, `B`, `C`, `D` options, one unambiguous correct answer.
  - Every distractor must reflect a real, plausible misconception.
  - Match length, specificity, and tone across all 4 options — **never** make the right option noticeably longer or more detailed.
- **`concept`** (True / False):
  - One crisp, verifiable proposition (`true` or `false`). Do not phrase as "Which of the following...".
- **`fill_in_blank`**:
  - Include **exactly one** `____` (four underscores) marking a single canonical term/phrase/value.
- **`short_answer`** / **`written`** / **`coding`**:
  - Clear prompt specifying expected scope, constraints, or edge cases.

Include concise source citations (`[p.N]` or `[filename]`) when grounded in retrieved materials.

## Interactive Presentation & Post-Quiz Loop

- If the learner wants to **practice interactively**, present the **questions only** first (withholding the answer key and explanations until they reply!). Once they answer, grade every item clearly with explanations, then run the Turn-4 recording loop:
  - Call `question_bank(action="record", ...)` with explicit `question_type` and `category` for every graded/missed item.
  - For `short_answer` / `written` items, apply a clear rubric threshold (e.g., pass requires hitting all core criteria / key derivation steps, otherwise mark `is_correct=False`).
  - To resolve a previously missed item in the bank, pass its **exact original stem** with `is_correct=True`.
- If the learner explicitly asks for a **worksheet / exam with solutions**, present the questions followed by a clearly separated **Answer Key & Explanations** section.
- For foreign-language drills, keep target-language text verbatim and avoid premature translations.
