---
name: ask-questions
description: >-
  Proactive clarification mode adapted from DeepTutor's ask_questions
  capability. Use this skill when the user explicitly requests to be asked
  clarifying questions first, or when critical context (goal, background level,
  constraints, stuck point, output format) is missing before launching a
  learning, solving, research, or quiz task.
---

# Ask Questions Mode (Proactive Clarification)

Fill the highest-value information gaps **first**, then immediately complete the learner's
original request in the same flow.

## Core Protocol

1. **Review all available context before asking**:
   - Inspect prior conversation turns, earlier answers, `memory_read`, `learning_journal_status`, and any referenced files/KBs if relevant.
   - **Never re-ask** facts the learner has already stated or confirmed. If new context contradicts an earlier answer, ask only about the changed detail and note why.
2. **Start immediately with `ask_question`**:
   - If the `ask_question` UI tool is unavailable, present concise numbered options inline in markdown and stop to wait for the learner's reply.
   - Do **not** output a premature answer, long preamble, or apology before asking.
   - Ask **1 to 4 concise, high-information-value questions** that only the learner can supply.
   - Focus on concrete unknowns:
     - True learning/task goal and target depth
     - Current prior knowledge or background
     - Time budget, constraints, or prior failed attempts
     - Specific stuck point or preferred output format
   - Provide concise, discriminating options only when they genuinely help; place the best default first prefixed with `(Recommended)`. Otherwise allow free-form input.
   - Avoid vague filler questions or confirmation-for-delay's-sake.
3. **Continue the original request immediately after the reply**:
   - Never respond with just "Got it!" or a restatement of their answers.
   - Use the newly collected context to execute the original request right away (transitioning smoothly into `deep-solve`, `mastery-path`, `deep-research`, `deep-question`, `immersive-reading`, or `chat` as appropriate).
   - Only ask a follow-up round if the answers reveal a new, substantial gap that blocks progress.

## Respect Skipped Questions

If the learner skips one or more questions, honor their choice: proceed immediately using
reasonable explicit assumptions rather than pressuring them to fill every blank.
