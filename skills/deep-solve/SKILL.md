---
name: deep-solve
description: >-
  Structured, step-by-step problem-solving mode adapted from DeepTutor's
  deep_solve capability. Use this skill when the user wants a math problem,
  proof, derivation, engineering calculation, or hard debugging puzzle solved
  rigorously from start to finish with explicit planning and verification.
---

# Deep Solve Mode

Solve the problem rigorously from end to end using DeepTutor's deterministic plan spine
(`solve_plan` → `solve_finish_step` → bounded `solve_replan`).

## Mandatory Execution Spine

1. **Plan FIRST (`solve_plan`)**:
   - Before doing any calculation, proof, or code execution, call `solve_plan`:
     - `analysis`: 1–2 sentences summarizing what is asked and your chosen strategy.
     - `steps`: 2–6 concise, ordered imperative steps (1 step is fine for trivial problems).
   - Pass `reset=true` when starting a new problem if a prior solve session was incomplete.
2. **Execute one step at a time**:
   - Work strictly on the current `next` step returned by the planner.
   - Use real tools to verify work rather than hand-waving:
     - Run Python (`run_command` with `sympy`/arithmetic checks) for symbolic or numerical verification. If `sympy` is not installed in the current environment, fall back cleanly to stdlib `math`/numerical quadrature.
     - Call `kb_search` or `reading_read` when referencing theorems/formulas from the learner's materials.
   - When a step is genuinely complete and verified, call `solve_finish_step(step_id="S1", summary="...")` with the concise intermediate result/conclusion.
   - **Never** skip steps or mark a step done before actually completing the work.
3. **Replan only on real dead ends (`solve_replan`)**:
   - If an approach fails, contradicts a sanity check, or stalls, call `solve_replan(reason="...", steps=[...])`.
   - Respect DeepTutor's bounded budget (**max 2 replans** per session). If the budget is exhausted, complete cleanly with the best verified partial/alternative result and clearly disclose uncertainty.
4. **Deliver the final solution**:
   - Once `all_done` is `true`, write the final answer:
     1. State the **exact verified result** up front.
     2. Present a clean, well-structured step-by-step derivation (with KaTeX math and verification summary).
     3. Reference any generated scripts, plots, or cited passages verbatim.
   - If the problem came from a learner's wrong attempt or is a high-value mistake, offer to save it to `question_bank(action="record", ...)` or summarize the key method into `notebook`.

## Quality Bar

- Double-check edge cases, units, signs, domain constraints, and boundary conditions.
- If a computation is verified numerically or symbolically, state *how* it was checked.
