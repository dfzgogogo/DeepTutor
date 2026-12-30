"""Bridge for DeepTutor's Mastery Path engine (9 tools).

Reuses :mod:`deeptutor.learning` directly for deterministic grading, mastery
gates, SM-2 spaced repetition, prerequisite validation, and atomic outline
revisions — with **zero** internal LLM calls. Host reasoning evaluates
qualitative (Feynman) responses and calls :func:`mastery_assess`.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from .runtime import MCPToolSpec, SessionState, error_payload, json_dump, parse_int_arg

_ALLOWED_KP_TYPES = ("memory", "procedure", "concept", "design")
_ALLOWED_QUESTION_TYPES = ("choice", "short", "open")
_ALLOWED_MODES = ("outline", "study", "review")
_PROFILE_FIELDS = (
    "prior_knowledge",
    "target_level",
    "time_budget",
    "preferences",
    "teaching_strategy",
    "notes",
)


def _new_service() -> Any:
    from deeptutor.learning.service import LearningService
    from deeptutor.learning.storage import LearningStore

    return LearningService(LearningStore())


def _resolve_path_id(args: dict[str, Any], state: SessionState) -> str:
    return str(args.get("path_id") or state.active_mastery_path_id or "").strip()


def _parse_modules(raw_modules: Any) -> tuple[list[Any], dict[str, Any]]:
    from deeptutor.learning.models import KnowledgePoint, KnowledgeType, LearningModule
    from deeptutor.learning.objective_relations import RelationRefs, normalize_refs

    if not isinstance(raw_modules, list) or not raw_modules:
        raise ValueError("modules must be a non-empty list of module objects.")

    modules: list[LearningModule] = []
    relation_refs: dict[str, RelationRefs] = {}
    for mod_idx, raw_mod in enumerate(raw_modules):
        if not isinstance(raw_mod, dict):
            raise TypeError(f"Module at index {mod_idx} must be an object.")
        mod_name = str(raw_mod.get("name") or "").strip()
        if not mod_name:
            raise ValueError(f"Module at index {mod_idx} is missing 'name'.")
        mod_id = str(
            raw_mod.get("id") or f"M{mod_idx + 1}_{uuid.uuid4().hex[:6]}"
        ).strip()
        mod_objective = str(raw_mod.get("objective") or "").strip()

        raw_kps = raw_mod.get("knowledge_points")
        if not isinstance(raw_kps, list) or not raw_kps:
            raise ValueError(
                f"Module {mod_name!r} must include a non-empty 'knowledge_points' list."
            )

        kps: list[KnowledgePoint] = []
        for kp_idx, raw_kp in enumerate(raw_kps):
            if not isinstance(raw_kp, dict):
                raise TypeError(
                    f"Knowledge point {kp_idx} in module {mod_name!r} must be an object."
                )
            kp_name = str(raw_kp.get("name") or "").strip()
            if len(kp_name) < 2:
                raise ValueError(
                    f"Knowledge point name in module {mod_name!r} must be at least 2 characters."
                )
            raw_type = str(raw_kp.get("type") or "concept").strip().lower()
            if raw_type not in _ALLOWED_KP_TYPES:
                raise ValueError(
                    f"Invalid knowledge point type {raw_type!r}; expected one of {_ALLOWED_KP_TYPES}."
                )
            kp_id = str(raw_kp.get("id") or f"kp_{uuid.uuid4().hex[:8]}").strip()
            client_ref = str(raw_kp.get("client_ref") or "").strip()
            raw_prereq_ids = raw_kp.get("prerequisite_ids")
            prereq_ids = (
                [str(item).strip() for item in raw_prereq_ids if str(item).strip()]
                if isinstance(raw_prereq_ids, list)
                else []
            )
            prereq_refs = normalize_refs(
                raw_kp.get("prerequisite_refs"), label="prerequisite"
            )
            source_refs = normalize_refs(
                raw_kp.get("topic_source_refs"), label="topic source"
            )
            kps.append(
                KnowledgePoint(
                    id=kp_id,
                    name=kp_name,
                    type=KnowledgeType(raw_type),
                    module_id=mod_id,
                    prerequisite_ids=prereq_ids,
                )
            )
            if client_ref or prereq_refs or source_refs:
                # Merge explicit prerequisite_ids so resolve_relation_refs never
                # wipes them when only client_ref or topic_source_refs is set.
                combined_prereq_refs = list(
                    dict.fromkeys([*prereq_ids, *prereq_refs])
                )
                relation_refs[kp_id] = RelationRefs(
                    client_ref=client_ref,
                    prerequisite_refs=combined_prereq_refs,
                    topic_source_refs=source_refs,
                )
        modules.append(
            LearningModule(
                id=mod_id,
                name=mod_name,
                order=mod_idx,
                objective=mod_objective,
                knowledge_points=kps,
            )
        )
    return modules, relation_refs


def _resolve_revision_prereqs(
    modules: list[Any], relation_refs: dict[str, Any]
) -> None:
    """Resolve prerequisite_refs into prerequisite_ids before preview_module_revision.

    LearningService.preview_module_revision does not accept relation_refs, so
    resolving them here ensures both explicit prerequisite_ids and client_ref-based
    prerequisite_refs survive preview and commit.
    """
    if not relation_refs:
        return
    aliases: dict[str, str] = {
        kp.id: kp.id for mod in modules for kp in mod.knowledge_points
    }
    for kp_id, specs in relation_refs.items():
        alias = str(getattr(specs, "client_ref", "") or "").strip()
        if not alias:
            continue
        if alias in aliases and aliases[alias] != kp_id:
            raise ValueError(f"Objective reference {alias!r} is ambiguous.")
        aliases[alias] = kp_id

    for mod in modules:
        for kp in mod.knowledge_points:
            specs = relation_refs.get(kp.id)
            if specs is None:
                continue
            resolved: list[str] = list(dict.fromkeys(kp.prerequisite_ids or ()))
            for ref in getattr(specs, "prerequisite_refs", ()) or ():
                if ref not in aliases:
                    raise ValueError(
                        f"Objective {kp.name!r} has unknown prerequisite ref {ref!r}."
                    )
                target_id = aliases[ref]
                if target_id not in resolved:
                    resolved.append(target_id)
            kp.prerequisite_ids = resolved


def _parse_choice_options(raw_options: Any) -> list[Any]:
    from deeptutor.capabilities.mastery.choices import (
        parse_options,
        read_option_objects,
    )
    from deeptutor.learning.models import PendingOption

    if not raw_options:
        return []
    if isinstance(raw_options, dict):
        return [
            PendingOption(label=str(k).strip().upper(), body=str(v).strip())
            for k, v in raw_options.items()
            if str(k).strip() and str(v).strip()
        ]
    if isinstance(raw_options, list):
        parsed_objs = read_option_objects(raw_options)
        if parsed_objs is not None:
            entries, _ = parsed_objs
            return [
                PendingOption(label=e["label"], body=e["body"])
                for e in entries
                if e.get("label") and e.get("body")
            ]
        label_map = parse_options([str(item) for item in raw_options])
        return [
            PendingOption(label=label, body=body)
            for label, body in label_map.items()
            if label and body
        ]
    raise ValueError(
        "options must be an object ({'A': '...'}) or a list of option strings/objects."
    )


def _profile_dict(progress: Any) -> dict[str, Any]:
    profile = getattr(progress, "learner_profile", None)
    if profile is None:
        return {}
    return {
        field: getattr(profile, field, "")
        for field in _PROFILE_FIELDS
        if getattr(profile, field, "")
    }


def _status_payload(service: Any, progress: Any, mode: str) -> dict[str, Any]:
    from deeptutor.learning.pending import public_pending_question
    from deeptutor.learning.policy import due_reviews, map_summary, next_objective

    interaction = service.store.get_active_interaction(progress.book_id)
    nxt = next_objective(progress, interaction=interaction)
    reviews = due_reviews(progress)
    profile = _profile_dict(progress)
    overview = map_summary(progress)
    counts = overview.get("counts", {})
    intake_needed = not profile and counts.get("mastered", 0) == 0

    pending_payload: dict[str, Any] | None = None
    if interaction is not None:
        pub = public_pending_question(interaction.question)
        pending_payload = {
            "question_id": interaction.interaction_id,
            "status": interaction.status.value,
            "user_answer": interaction.user_answer,
            "question": pub.model_dump() if hasattr(pub, "model_dump") else pub,
        }

    return {
        "ok": True,
        "path_id": progress.book_id,
        "path_name": progress.name,
        "mode": mode,
        "revision": progress.version,
        "learner_profile": profile,
        "intake_needed": intake_needed,
        "next": nxt.model_dump() if hasattr(nxt, "model_dump") else vars(nxt),
        "due_reviews": [
            {
                "knowledge_point_id": task.knowledge_point_id,
                "due_at": task.due_at,
                "interval_days": getattr(task, "interval_days", None),
            }
            for task in reviews
        ],
        "pending_interaction": pending_payload,
        "map": overview,
    }


def build_mastery_tools(state: SessionState) -> list[MCPToolSpec]:
    """Return the nine Mastery Path MCP tool specifications."""

    async def mastery_paths(_args: dict[str, Any]) -> str:
        service = _new_service()
        overviews = await asyncio.to_thread(service.list_path_overviews)
        paths = [
            {**row, "active": row.get("path_id") == state.active_mastery_path_id}
            for row in overviews
        ]
        return json_dump(
            {
                "ok": True,
                "active_path_id": state.active_mastery_path_id,
                "paths": paths,
            }
        )

    async def mastery_build(args: dict[str, Any]) -> str:
        from deeptutor.learning.models import TopicMetadata

        path_name = str(args.get("path_name") or "").strip()
        goal = str(args.get("goal") or path_name).strip()
        mode = str(args.get("mode") or "replace").strip().lower()
        if mode not in {"replace", "append"}:
            return error_payload("mode must be 'replace' or 'append'.")

        try:
            modules, relation_refs = _parse_modules(args.get("modules"))
        except (ValueError, TypeError) as exc:
            return error_payload(str(exc))

        explicit_pid = str(args.get("path_id") or "").strip()
        service = _new_service()

        try:
            if explicit_pid and service.store.exists(explicit_pid):
                progress = await asyncio.to_thread(
                    service.replace_modules_for_path,
                    explicit_pid,
                    modules,
                    append=(mode == "append"),
                    name=path_name,
                    relation_refs=relation_refs or None,
                    fresh_identity=True,
                )
                pid = explicit_pid
            else:
                if not path_name:
                    return error_payload(
                        "mastery_build requires 'path_name' when creating a path."
                    )
                pid = explicit_pid or f"topic_{uuid.uuid4().hex[:8]}"
                metadata = TopicMetadata(path_id=pid, goal=goal)
                progress = await asyncio.to_thread(
                    service.create_topic,
                    pid,
                    name=path_name,
                    modules=modules,
                    metadata=metadata,
                    sources=[],
                    relation_refs=relation_refs or None,
                )
            state.active_mastery_path_id = pid
            state.set_mastery_mode(pid, "outline")
            return json_dump(
                _status_payload(service, progress, state.get_mastery_mode(pid))
            )
        except (ValueError, RuntimeError) as exc:
            return error_payload(str(exc))

    async def mastery_status(args: dict[str, Any]) -> str:
        pid = _resolve_path_id(args, state)
        if not pid:
            return error_payload(
                "No active mastery path. Call mastery_paths or mastery_build."
            )
        service = _new_service()
        progress = await asyncio.to_thread(service.store.load, pid)
        if progress is None:
            return error_payload(f"Unknown mastery path {pid!r}.")
        state.active_mastery_path_id = pid
        return json_dump(
            _status_payload(service, progress, state.get_mastery_mode(pid))
        )

    async def mastery_profile(args: dict[str, Any]) -> str:
        pid = _resolve_path_id(args, state)
        if not pid:
            return error_payload(
                "No active mastery path. Call mastery_build or mastery_control(action='switch_path', path_id=...) first."
            )
        fields = {
            key: str(args[key]).strip()
            for key in _PROFILE_FIELDS
            if key in args and args[key] is not None and str(args[key]).strip()
        }
        if not fields:
            return error_payload(
                f"Provide at least one profile field: {', '.join(_PROFILE_FIELDS)}."
            )
        service = _new_service()
        if not await asyncio.to_thread(service.store.exists, pid):
            return error_payload(f"Unknown mastery path {pid!r}.", path_id=pid)
        try:
            progress, changed = await asyncio.to_thread(
                service.record_learner_profile,
                pid,
                fields=fields,
                session_id="antigravity",
            )
            return json_dump(
                {
                    "ok": True,
                    "path_id": pid,
                    "changed_fields": changed,
                    "learner_profile": _profile_dict(progress),
                }
            )
        except (ValueError, RuntimeError) as exc:
            return error_payload(str(exc), path_id=pid)

    async def mastery_quiz(args: dict[str, Any]) -> str:
        from deeptutor.learning.models import PendingQuestion
        from deeptutor.learning.policy import (
            QUALITATIVE_TYPES,
            find_knowledge_point,
            is_mastered,
        )

        pid = _resolve_path_id(args, state)
        if not pid:
            return error_payload("No active mastery path. Call mastery_build first.")
        mode = state.get_mastery_mode(pid)
        if mode == "outline":
            return error_payload(
                "Cannot pose quiz questions in 'outline' mode. Switch to 'study' or 'review' first."
            )

        kp_id = str(args.get("knowledge_point_id") or "").strip()
        qtype = str(args.get("question_type") or "choice").strip().lower()
        prompt = str(args.get("prompt") or args.get("question") or "").strip()
        expected = str(args.get("expected_answer") or "").strip()
        explanation = str(args.get("explanation") or "").strip()
        difficulty = str(args.get("difficulty") or "medium").strip().lower()
        pending_action = str(args.get("pending_action") or "retain").strip().lower()
        request_id = str(args.get("request_id") or "").strip()
        if request_id and (pid, request_id) in state.mastery_quiz_requests:
            cached = state.mastery_quiz_requests[(pid, request_id)]
            return json_dump({**cached, "replayed": True})
        if qtype not in _ALLOWED_QUESTION_TYPES:
            return error_payload(
                f"question_type must be one of {_ALLOWED_QUESTION_TYPES}."
            )
        if not kp_id or not prompt or not expected:
            return error_payload(
                "mastery_quiz requires 'knowledge_point_id', 'prompt', and 'expected_answer'."
            )

        service = _new_service()
        progress = await asyncio.to_thread(service.store.load, pid)
        if progress is None:
            return error_payload(f"Unknown mastery path {pid!r}.")
        kp, mod_id, _ = find_knowledge_point(progress, kp_id)
        if kp is None:
            return error_payload(f"Unknown knowledge_point_id {kp_id!r}.")
        if kp.type in QUALITATIVE_TYPES:
            return error_payload(
                f"Objective {kp.name!r} is type {kp.type.value!r}; assess it with mastery_assess."
            )
        if mode == "review" and not is_mastered(progress, kp):
            return error_payload(
                f"Review mode only tests mastered objectives; {kp.name!r} is not mastered yet."
            )

        try:
            options = _parse_choice_options(args.get("options"))
        except ValueError as exc:
            return error_payload(str(exc))

        if qtype == "choice":
            if len(options) < 2:
                return error_payload(
                    "choice questions require at least 2 options with label/body."
                )
            expected = expected.upper()
            valid_labels = {opt.label for opt in options}
            if expected not in valid_labels:
                return error_payload(
                    f"expected_answer {expected!r} must match one of option labels {sorted(valid_labels)}."
                )

        qid = f"q_{uuid.uuid4().hex[:10]}"
        pending = PendingQuestion(
            question_id=qid,
            knowledge_point_id=kp.id,
            module_id=kp.module_id or (mod_id if isinstance(mod_id, str) else ""),
            prompt=prompt,
            question_type=qtype,
            expected_answer=expected,
            options=options,
            explanation=explanation,
            difficulty=difficulty
            if difficulty in {"easy", "medium", "hard"}
            else "medium",
        )
        try:
            _, interaction, created = await asyncio.to_thread(
                service.register_question,
                pid,
                pending,
                pending_action=pending_action,
                session_id="antigravity",
                turn_id=request_id,
                mastery_mode=mode,
            )
            await asyncio.to_thread(
                service.mark_question_awaiting,
                pid,
                interaction_id=interaction.interaction_id,
                session_id="antigravity",
            )
            payload = {
                "ok": True,
                "path_id": pid,
                "question_id": interaction.interaction_id,
                "knowledge_point_id": kp.id,
                "question_type": qtype,
                "prompt": prompt,
                "options": [{"label": o.label, "body": o.body} for o in options],
                "difficulty": pending.difficulty,
                "replayed": not created,
            }
            if request_id:
                state.mastery_quiz_requests[(pid, request_id)] = dict(payload)
            return json_dump(payload)
        except (ValueError, RuntimeError) as exc:
            return error_payload(str(exc), path_id=pid)

    async def mastery_grade(args: dict[str, Any]) -> str:
        from deeptutor.capabilities.mastery.choices import resolve_choice_submission
        from deeptutor.learning.models import InteractionStatus
        from deeptutor.learning.policy import (
            display_mastery,
            find_knowledge_point,
            gate_kind,
            gate_threshold,
            is_mastered,
            next_objective,
        )
        from deeptutor.learning.review_strategy import scheduler_for_path
        from deeptutor.tools.question_bank import run_question_bank

        pid = _resolve_path_id(args, state)
        if not pid:
            return error_payload("No active mastery path.")
        answer = str(args.get("answer") or "").strip()
        qid = str(args.get("question_id") or "").strip()
        sync_qb = bool(args.get("sync_question_bank", True))
        request_id = str(args.get("request_id") or "").strip()
        if request_id and (pid, request_id) in state.mastery_grade_requests:
            cached = state.mastery_grade_requests[(pid, request_id)]
            return json_dump(
                {**cached, "replayed": True, "question_bank_synced": False}
            )
        if not answer:
            return error_payload("mastery_grade requires the learner's 'answer'.")

        service = _new_service()
        mode = state.get_mastery_mode(pid)
        interaction = (
            service.store.get_interaction(pid, qid)
            if qid
            else service.store.get_active_interaction(pid)
        )
        if interaction is None:
            return error_payload(
                "No pending mastery question found to grade.", path_id=pid
            )

        question = interaction.question
        choice_map = question.choice_map if question.question_type == "choice" else {}
        answer_for_grading = answer
        if choice_map:
            resolved = resolve_choice_submission(answer, choice_map)
            if not resolved:
                return error_payload(
                    f"Unreadable choice answer {answer!r}; valid labels are {sorted(choice_map)}.",
                    question_id=interaction.interaction_id,
                )
            answer_for_grading = resolved

        try:
            if interaction.status in {
                InteractionStatus.REGISTERED,
                InteractionStatus.AWAITING_INPUT,
            }:
                await asyncio.to_thread(
                    service.record_question_answer,
                    pid,
                    answer,
                    interaction_id=interaction.interaction_id,
                    session_id="antigravity",
                )
            scheduler = await asyncio.to_thread(scheduler_for_path, service.store, pid)
            progress, graded, replayed = await asyncio.to_thread(
                service.grade_interaction,
                pid,
                answer=answer,
                question_id=interaction.interaction_id,
                answer_for_grading=answer_for_grading,
                expected_answer=question.expected_answer,
                resolved_choice_options=choice_map or None,
                scheduler=scheduler,
                session_id="antigravity",
                turn_id=request_id,
                mastery_mode=mode,
            )
        except (ValueError, RuntimeError) as exc:
            return error_payload(
                str(exc), path_id=pid, question_id=interaction.interaction_id
            )

        result = graded.result or {}
        is_correct = result.get("is_correct")
        kp, _, _ = find_knowledge_point(progress, question.knowledge_point_id)
        mastered = bool(kp and is_mastered(progress, kp))
        next_review_at = None
        for task in getattr(progress, "review_queue", ()):
            if task.knowledge_point_id == question.knowledge_point_id:
                next_review_at = task.due_at
                break

        qb_synced = False
        if sync_qb and is_correct is False and not replayed:
            qb_out = await run_question_bank(
                action="record",
                question=question.prompt,
                user_answer=answer,
                correct_answer=question.expected_answer,
                explanation=question.explanation,
                question_type=question.question_type,
                is_correct=False,
                category=progress.name or "Mastery Path",
            )
            qb_synced = qb_out.ok

        nxt = next_objective(
            progress, interaction=service.store.get_active_interaction(pid)
        )
        payload = {
            "ok": True,
            "path_id": pid,
            "question_id": graded.interaction_id,
            "knowledge_point_id": question.knowledge_point_id,
            "is_correct": is_correct,
            "expected_answer": question.expected_answer,
            "explanation": question.explanation,
            "mastered": mastered,
            "mastery_level": display_mastery(progress, kp) if kp else 0.0,
            "gate_kind": gate_kind(kp) if kp else "",
            "gate_threshold": gate_threshold(kp.type) if kp else 0.0,
            "next_review_at": next_review_at,
            "question_bank_synced": qb_synced,
            "replayed": replayed,
            "next": nxt.model_dump() if hasattr(nxt, "model_dump") else vars(nxt),
        }
        if request_id:
            state.mastery_grade_requests[(pid, request_id)] = dict(payload)
        return json_dump(payload)

    async def mastery_assess(args: dict[str, Any]) -> str:
        from deeptutor.learning.policy import (
            QUALITATIVE_TYPES,
            display_mastery,
            find_knowledge_point,
            is_mastered,
            next_objective,
        )
        from deeptutor.learning.review_strategy import scheduler_for_path

        pid = _resolve_path_id(args, state)
        if not pid:
            return error_payload("No active mastery path.")
        mode = state.get_mastery_mode(pid)
        if mode == "outline":
            return error_payload("Cannot record mastery assessment in 'outline' mode.")

        kp_id = str(args.get("knowledge_point_id") or "").strip()
        if "passed" not in args:
            return error_payload("mastery_assess requires boolean 'passed'.")
        passed = bool(args["passed"])
        evidence = str(args.get("evidence") or "").strip()

        service = _new_service()
        progress = await asyncio.to_thread(service.store.load, pid)
        if progress is None:
            return error_payload(f"Unknown mastery path {pid!r}.")
        kp, _, _ = find_knowledge_point(progress, kp_id)
        if kp is None:
            return error_payload(f"Unknown knowledge_point_id {kp_id!r}.")
        if kp.type not in QUALITATIVE_TYPES:
            return error_payload(
                f"Objective {kp.name!r} is type {kp.type.value!r}; use mastery_quiz + mastery_grade."
            )

        try:
            scheduler = await asyncio.to_thread(scheduler_for_path, service.store, pid)
            updated = await asyncio.to_thread(
                service.record_qualitative_for_path,
                pid,
                kp.id,
                passed=passed,
                evidence=evidence,
                scheduler=scheduler,
                session_id="antigravity",
                turn_id=f"assess_{uuid.uuid4().hex[:12]}",
                mastery_mode=mode,
            )
        except (ValueError, RuntimeError) as exc:
            return error_payload(str(exc), path_id=pid, knowledge_point_id=kp.id)

        kp_after, _, _ = find_knowledge_point(updated, kp.id)
        next_review_at = None
        for task in getattr(updated, "review_queue", ()):
            if task.knowledge_point_id == kp.id:
                next_review_at = task.due_at
                break
        unmastered_prerequisites: list[dict[str, str]] = []
        if kp_after is not None:
            for prereq_id in getattr(kp_after, "prerequisite_ids", ()) or ():
                prereq_kp, _, _ = find_knowledge_point(updated, prereq_id)
                if prereq_kp is None or not is_mastered(updated, prereq_kp):
                    unmastered_prerequisites.append(
                        {
                            "id": prereq_id,
                            "name": prereq_kp.name if prereq_kp is not None else prereq_id,
                        }
                    )
        nxt = next_objective(
            updated, interaction=service.store.get_active_interaction(pid)
        )
        payload: dict[str, Any] = {
            "ok": True,
            "path_id": pid,
            "knowledge_point_id": kp.id,
            "passed": passed,
            "mastered": bool(kp_after and is_mastered(updated, kp_after)),
            "mastery_level": display_mastery(updated, kp_after)
            if kp_after
            else 0.0,
            "next_review_at": next_review_at,
            "next": nxt.model_dump() if hasattr(nxt, "model_dump") else vars(nxt),
        }
        if unmastered_prerequisites:
            names = ", ".join(item["name"] for item in unmastered_prerequisites)
            payload["unmastered_prerequisites"] = unmastered_prerequisites
            payload["warning"] = (
                f"Assessed while prerequisite(s) are not yet mastered: {names}."
            )
        rep_state = getattr(updated, "repetition_states", {}).get(kp.id)
        if passed and rep_state is not None and getattr(rep_state, "scheduled_after_failure", False):
            payload["review_schedule_note"] = (
                "Same-session pass refreshes recall without postponing the original review deadline."
            )
        return json_dump(payload)

    async def mastery_revise(args: dict[str, Any]) -> str:
        pid = _resolve_path_id(args, state)
        if not pid:
            return error_payload("No active mastery path.")
        action = str(args.get("action") or "preview").strip().lower()
        service = _new_service()
        if not await asyncio.to_thread(service.store.exists, pid):
            return error_payload(f"Unknown mastery path {pid!r}.", path_id=pid)

        try:
            if action == "preview":
                modules, relation_refs = _parse_modules(args.get("modules"))
                _resolve_revision_prereqs(modules, relation_refs)
                module_order = args.get("module_order")
                if isinstance(module_order, list) and module_order:
                    order_map = {str(mid): idx for idx, mid in enumerate(module_order)}
                    if set(order_map) != {m.id for m in modules}:
                        return error_payload(
                            "module_order must contain every module id exactly once."
                        )
                    modules.sort(key=lambda m: order_map[m.id])
                    for idx, mod in enumerate(modules):
                        mod.order = idx
                with service.store.transaction(pid) as tx:
                    expected_revision = tx.base_revision
                preview, _proposed = await asyncio.to_thread(
                    service.preview_module_revision,
                    pid,
                    modules,
                    expected_revision=expected_revision,
                    session_id="antigravity",
                    request_id=f"prev_{uuid.uuid4().hex[:10]}",
                )
                return json_dump({"ok": True, "path_id": pid, "preview": preview})

            if action == "commit":
                if "preview_id" not in args:
                    return error_payload("action='commit' requires 'preview_id'.")
                preview_id = parse_int_arg(args, "preview_id")
                progress, receipt = await asyncio.to_thread(
                    service.commit_module_revision,
                    pid,
                    preview_id,
                    session_id="antigravity",
                    request_id=f"comm_{uuid.uuid4().hex[:10]}",
                )
                return json_dump(
                    {
                        "ok": True,
                        "path_id": pid,
                        "receipt": receipt,
                        "status": _status_payload(
                            service, progress, state.get_mastery_mode(pid)
                        ),
                    }
                )

            return error_payload("action must be 'preview' or 'commit'.")
        except (ValueError, TypeError, KeyError, RuntimeError) as exc:
            return error_payload(str(exc), path_id=pid)

    async def mastery_control(args: dict[str, Any]) -> str:
        action = str(args.get("action") or "").strip().lower()
        pid = _resolve_path_id(args, state)
        service = _new_service()

        try:
            if action == "switch_path":
                target = str(args.get("path_id") or "").strip()
                if not target:
                    return error_payload("action='switch_path' requires 'path_id'.")
                progress = await asyncio.to_thread(service.store.load, target)
                if progress is None:
                    return error_payload(f"Unknown mastery path {target!r}.")
                state.active_mastery_path_id = target
                return json_dump(
                    _status_payload(service, progress, state.get_mastery_mode(target))
                )

            if not pid:
                return error_payload("No active mastery path.")

            if action == "set_mode":
                new_mode = str(args.get("mode") or "").strip().lower()
                if new_mode not in _ALLOWED_MODES:
                    return error_payload(f"mode must be one of {_ALLOWED_MODES}.")
                state.set_mastery_mode(pid, new_mode)
                return json_dump({"ok": True, "path_id": pid, "mode": new_mode})

            if action == "defer_objective":
                kp_id = str(args.get("knowledge_point_id") or "").strip()
                note = str(args.get("note") or "").strip()
                if not kp_id:
                    return error_payload(
                        "action='defer_objective' requires 'knowledge_point_id'."
                    )
                progress, detail = await asyncio.to_thread(
                    service.defer_objective,
                    pid,
                    kp_id,
                    note=note,
                    session_id="antigravity",
                )
                return json_dump(
                    {
                        "ok": True,
                        "path_id": pid,
                        "deferred": detail,
                        "status": _status_payload(
                            service, progress, state.get_mastery_mode(pid)
                        ),
                    }
                )

            if action == "skip_question":
                progress, abandoned = await asyncio.to_thread(
                    service.abandon_active_question, pid
                )
                payload: dict[str, Any] = {
                    "ok": True,
                    "path_id": pid,
                    "abandoned": abandoned,
                    "status": _status_payload(
                        service, progress, state.get_mastery_mode(pid)
                    ),
                }
                if not abandoned:
                    payload["note"] = "No open pending question to skip."
                return json_dump(payload)

            return error_payload(
                "Unknown action. Expected 'set_mode', 'switch_path', 'defer_objective', or 'skip_question'."
            )
        except (ValueError, RuntimeError) as exc:
            return error_payload(str(exc), path_id=pid)

    return [
        MCPToolSpec(
            name="mastery_paths",
            description="List all persisted Mastery Path curricula and highlight the active path.",
            input_schema={"type": "object", "properties": {}},
            handler=mastery_paths,
        ),
        MCPToolSpec(
            name="mastery_build",
            description=(
                "Create a new Mastery Path syllabus or replace/append modules on an existing path. "
                "Sets the path active in 'outline' mode."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "path_name": {"type": "string"},
                    "goal": {"type": "string"},
                    "path_id": {"type": "string"},
                    "mode": {"type": "string", "enum": ["replace", "append"]},
                    "modules": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "string"},
                                "name": {"type": "string"},
                                "objective": {"type": "string"},
                                "knowledge_points": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "properties": {
                                            "id": {"type": "string"},
                                            "name": {"type": "string"},
                                            "type": {
                                                "type": "string",
                                                "enum": list(_ALLOWED_KP_TYPES),
                                            },
                                            "client_ref": {"type": "string"},
                                            "prerequisite_refs": {
                                                "type": "array",
                                                "items": {"type": "string"},
                                            },
                                        },
                                        "required": ["name", "type"],
                                    },
                                },
                            },
                            "required": ["name", "knowledge_points"],
                        },
                    },
                },
                "required": ["path_name", "modules"],
            },
            handler=mastery_build,
        ),
        MCPToolSpec(
            name="mastery_status",
            description=(
                "Read the current Mastery Path snapshot: mode, learner profile, intake flag, "
                "next objective, due reviews, pending question, and full mastery map."
            ),
            input_schema={
                "type": "object",
                "properties": {"path_id": {"type": "string"}},
            },
            handler=mastery_status,
        ),
        MCPToolSpec(
            name="mastery_profile",
            description=(
                "Merge learner intake details or teaching preferences into the active Mastery Path. "
                "teaching_strategy must be 'probe_first' or 'teach_first'."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "path_id": {"type": "string"},
                    "prior_knowledge": {"type": "string"},
                    "target_level": {"type": "string"},
                    "time_budget": {"type": "string"},
                    "preferences": {"type": "string"},
                    "teaching_strategy": {
                        "type": "string",
                        "enum": ["probe_first", "teach_first"],
                    },
                    "notes": {"type": "string"},
                },
            },
            handler=mastery_profile,
        ),
        MCPToolSpec(
            name="mastery_quiz",
            description=(
                "Register a MEMORY or PROCEDURE quiz question for the active Mastery Path "
                "(rejected in 'outline' mode). Stores expected_answer server-side for deterministic grading."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "path_id": {"type": "string"},
                    "knowledge_point_id": {"type": "string"},
                    "question_type": {
                        "type": "string",
                        "enum": list(_ALLOWED_QUESTION_TYPES),
                    },
                    "prompt": {"type": "string"},
                    "options": {
                        "description": "Choice options as {'A': '...', 'B': '...'} or list of {label, body}.",
                    },
                    "expected_answer": {"type": "string"},
                    "explanation": {"type": "string"},
                    "difficulty": {
                        "type": "string",
                        "enum": ["easy", "medium", "hard"],
                    },
                    "pending_action": {
                        "type": "string",
                        "enum": ["retain", "replace"],
                    },
                    "request_id": {
                        "type": "string",
                        "description": "Optional idempotency key; replaying the same request_id returns the previous result with replayed=true without double-scoring.",
                    },
                },
                "required": ["knowledge_point_id", "prompt", "expected_answer"],
            },
            handler=mastery_quiz,
        ),
        MCPToolSpec(
            name="mastery_grade",
            description=(
                "Deterministically grade the learner's answer against the persisted Mastery Path "
                "question, update mastery level and SM-2 schedule, and sync wrong answers to Question Bank."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "path_id": {"type": "string"},
                    "question_id": {"type": "string"},
                    "answer": {"type": "string"},
                    "sync_question_bank": {"type": "boolean"},
                    "request_id": {
                        "type": "string",
                        "description": "Optional idempotency key; replaying the same request_id returns the previous result with replayed=true without double-scoring.",
                    },
                },
                "required": ["answer"],
            },
            handler=mastery_grade,
        ),
        MCPToolSpec(
            name="mastery_assess",
            description=(
                "Record a host-evaluated qualitative (Feynman) assessment for a CONCEPT or DESIGN "
                "objective and update mastery/SM-2 scheduling."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "path_id": {"type": "string"},
                    "knowledge_point_id": {"type": "string"},
                    "passed": {"type": "boolean"},
                    "evidence": {"type": "string"},
                },
                "required": ["knowledge_point_id", "passed"],
            },
            handler=mastery_assess,
        ),
        MCPToolSpec(
            name="mastery_revise",
            description=(
                "Atomically preview or commit structural revisions to a Mastery Path outline "
                "(action='preview' returns preview_id; action='commit' applies it)."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "path_id": {"type": "string"},
                    "action": {"type": "string", "enum": ["preview", "commit"]},
                    "modules": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "string"},
                                "name": {"type": "string"},
                                "objective": {"type": "string"},
                                "knowledge_points": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "properties": {
                                            "id": {"type": "string"},
                                            "name": {"type": "string"},
                                            "type": {
                                                "type": "string",
                                                "enum": list(_ALLOWED_KP_TYPES),
                                            },
                                            "prerequisite_ids": {
                                                "type": "array",
                                                "items": {"type": "string"},
                                            },
                                            "client_ref": {"type": "string"},
                                            "prerequisite_refs": {
                                                "type": "array",
                                                "items": {"type": "string"},
                                            },
                                        },
                                        "required": ["name", "type"],
                                    },
                                },
                            },
                            "required": ["name", "knowledge_points"],
                        },
                    },
                    "module_order": {"type": "array", "items": {"type": "string"}},
                    "preview_id": {"type": "integer"},
                },
                "required": ["action"],
            },
            handler=mastery_revise,
        ),
        MCPToolSpec(
            name="mastery_control",
            description=(
                "Control Mastery Path lifecycle: set_mode ('outline'|'study'|'review'), "
                "switch_path, defer_objective, or skip_question."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "set_mode",
                            "switch_path",
                            "defer_objective",
                            "skip_question",
                        ],
                    },
                    "path_id": {"type": "string"},
                    "mode": {"type": "string", "enum": list(_ALLOWED_MODES)},
                    "knowledge_point_id": {"type": "string"},
                    "note": {"type": "string"},
                },
                "required": ["action"],
            },
            handler=mastery_control,
        ),
    ]


__all__ = ["build_mastery_tools"]
