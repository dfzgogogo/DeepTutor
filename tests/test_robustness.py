"""Zero-token, offline P0/P1 robustness tests for antigravity-deeptutor.

Self-contained in ``tmp_path``, with minimal mocking of upstream ``deeptutor``.
Tests are written to surface real bugs truthfully rather than passing via
weakened assertions or broad skips.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from server.deeptutor_mcp_server import build_tool_registry
from server.reading_bridge import _extract_heuristic_headings
from server.runtime import SessionState, bootstrap_runtime

EXPECTED_TOOLS = (
    "solve_plan",
    "solve_finish_step",
    "solve_replan",
    "mastery_paths",
    "mastery_build",
    "mastery_status",
    "mastery_profile",
    "mastery_quiz",
    "mastery_grade",
    "mastery_assess",
    "mastery_revise",
    "mastery_control",
    "reading_open",
    "reading_outline",
    "reading_search",
    "reading_read",
    "reading_verify_quote",
    "reading_annotate",
    "memory_read",
    "memory_write",
    "learning_journal_status",
    "learning_journal_update",
    "question_bank",
    "notebook",
    "embedding_config",
    "kb_create",
    "kb_add_documents",
    "kb_list",
    "kb_files",
    "kb_search",
    "paper_search",
    "research_primary_source",
)


def _call_raw(registry, tool_name: str, args: dict):
    return asyncio.run(registry[tool_name].handler(args))


def _call_json(registry, tool_name: str, **args):
    raw = _call_raw(registry, tool_name, args)
    return json.loads(raw)


@pytest.fixture()
def isolated_registry(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    bootstrap_runtime(str(tmp_path))
    state = SessionState()
    return build_tool_registry(state), state, tmp_path


class _FakeUnitStore:
    def __init__(self, units: list[tuple[int, str]]) -> None:
        self._units = units

    def iter_units(self, _material_id: str):
        yield from self._units


def _make_pdf(
    path: Path,
    pages_text: list[str],
    *,
    fontname: str = "china-s",
    encrypt: bool = False,
) -> Path:
    pymupdf = pytest.importorskip("pymupdf")
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    for text in pages_text:
        page = doc.new_page()
        if text:
            page.insert_text((50, 72), text, fontname=fontname, fontsize=11)
        else:
            # Draw a simple rectangle to simulate a scanned/image-only page with no text layer.
            page.draw_rect(pymupdf.Rect(50, 50, 200, 150))
    if encrypt:
        doc.save(
            str(path),
            encryption=pymupdf.PDF_ENCRYPT_AES_256,
            owner_pw="owner-secret",
            user_pw="user-secret",
        )
    else:
        doc.save(str(path))
    doc.close()
    return path


# ---------------------------------------------------------------------------
# 1. Upstream deeptutor real contracts
# ---------------------------------------------------------------------------


def test_upstream_resolve_relation_refs_real_contract() -> None:
    from deeptutor.learning.models import KnowledgePoint, KnowledgeType, LearningModule
    from deeptutor.learning.objective_relations import (
        ObjectiveRelationError,
        RelationRefs,
        resolve_relation_refs,
    )

    kp_a = KnowledgePoint(id="kp_a", name="Phase", type=KnowledgeType.MEMORY, module_id="M1")
    kp_b = KnowledgePoint(
        id="kp_b",
        name="Interference",
        type=KnowledgeType.CONCEPT,
        module_id="M1",
        prerequisite_ids=["kp_a"],
    )
    kp_c = KnowledgePoint(
        id="kp_c",
        name="Fringe Analysis",
        type=KnowledgeType.PROCEDURE,
        module_id="M1",
    )
    module = LearningModule(
        id="M1",
        name="Optics",
        order=0,
        knowledge_points=[kp_a, kp_b, kp_c],
    )
    relation_refs = {
        "kp_b": RelationRefs(client_ref="interf", prerequisite_refs=["kp_a"]),
        "kp_c": RelationRefs(prerequisite_refs=["interf", "kp_a"]),
    }
    aliases = {"kp_a": "kp_a", "kp_b": "kp_b", "kp_c": "kp_c", "interf": "kp_b"}

    resolve_relation_refs(
        [module],
        relation_refs,
        prerequisite_aliases=aliases,
        source_aliases={},
        sources=[],
    )
    assert kp_b.prerequisite_ids == ["kp_a"]
    assert kp_c.prerequisite_ids == ["kp_b", "kp_a"]

    # Unknown ref must raise ObjectiveRelationError.
    with pytest.raises(ObjectiveRelationError):
        resolve_relation_refs(
            [module],
            {"kp_c": RelationRefs(prerequisite_refs=["missing_ref"])},
            prerequisite_aliases=aliases,
            source_aliases={},
            sources=[],
        )

    # Confirm upstream overwrites prerequisite_ids if caller omits them from relation_refs
    # (documents why mastery_bridge must merge explicit prerequisite_ids).
    kp_b.prerequisite_ids = ["kp_a"]
    resolve_relation_refs(
        [module],
        {"kp_b": RelationRefs(client_ref="interf", prerequisite_refs=[])},
        prerequisite_aliases=aliases,
        source_aliases={},
        sources=[],
    )
    assert kp_b.prerequisite_ids == []


def test_upstream_preview_and_commit_module_revision_real_contract(
    isolated_registry,
) -> None:
    from deeptutor.learning.models import (
        KnowledgePoint,
        KnowledgeType,
        LearningModule,
        TopicMetadata,
    )
    from deeptutor.learning.service import LearningService
    from deeptutor.learning.storage import LearningStore

    service = LearningService(LearningStore())
    pid = "topic_rev_contract"
    m1 = LearningModule(
        id="M1",
        name="Foundations",
        order=0,
        knowledge_points=[
            KnowledgePoint(id="kp1", name="Law of Reflection", type=KnowledgeType.MEMORY, module_id="M1")
        ],
    )
    initial = service.create_topic(
        pid,
        name="Optics",
        modules=[m1],
        metadata=TopicMetadata(path_id=pid, goal="Learn optics"),
        sources=[],
    )
    rev0 = initial.version

    m1_revised = LearningModule(
        id="M1",
        name="Foundations",
        order=0,
        knowledge_points=[
            KnowledgePoint(id="kp1", name="Law of Reflection", type=KnowledgeType.MEMORY, module_id="M1"),
            KnowledgePoint(
                id="kp2",
                name="Snell Law",
                type=KnowledgeType.PROCEDURE,
                module_id="M1",
                prerequisite_ids=["kp1"],
            ),
        ],
    )
    with service.store.transaction(pid) as tx:
        expected_rev = tx.base_revision

    preview, proposed = service.preview_module_revision(
        pid, [m1_revised], expected_revision=expected_rev, session_id="s1", request_id="r_prev"
    )
    assert isinstance(preview, dict)
    assert isinstance(preview["preview_id"], int)
    assert preview["base_revision"] == rev0
    assert proposed.book_id == pid

    committed, receipt = service.commit_module_revision(
        pid, preview["preview_id"], session_id="s1", request_id="r_comm"
    )
    assert committed.version > rev0
    assert receipt["preview_id"] == preview["preview_id"]


def test_upstream_register_question_real_contract(isolated_registry) -> None:
    from deeptutor.learning.models import (
        KnowledgePoint,
        KnowledgeType,
        LearningModule,
        PendingQuestion,
        TopicMetadata,
    )
    from deeptutor.learning.service import LearningService
    from deeptutor.learning.storage import LearningStore

    service = LearningService(LearningStore())
    pid = "topic_reg_contract"
    service.create_topic(
        pid,
        name="Calc",
        modules=[
            LearningModule(
                id="M1",
                name="Derivatives",
                order=0,
                knowledge_points=[
                    KnowledgePoint(id="kp1", name="Power Rule", type=KnowledgeType.PROCEDURE, module_id="M1")
                ],
            )
        ],
        metadata=TopicMetadata(path_id=pid, goal="Derivatives"),
        sources=[],
    )

    q1 = PendingQuestion(
        question_id="q_first",
        knowledge_point_id="kp1",
        module_id="M1",
        prompt="Differentiate x^3.",
        question_type="short",
        expected_answer="3x^2",
    )
    _prog1, inter1, created1 = service.register_question(
        pid, q1, pending_action="retain", session_id="sess_a", mastery_mode="study"
    )
    assert created1 is True

    # Same-session retain returns the existing interaction with created=False.
    q2 = PendingQuestion(
        question_id="q_second",
        knowledge_point_id="kp1",
        module_id="M1",
        prompt="Differentiate x^4.",
        question_type="short",
        expected_answer="4x^3",
    )
    _prog2, inter2, created2 = service.register_question(
        pid, q2, pending_action="retain", session_id="sess_a", mastery_mode="study"
    )
    assert created2 is False
    assert inter2.interaction_id == inter1.interaction_id


def test_upstream_question_bank_tool_and_run_question_bank_real_contract(
    isolated_registry,
) -> None:
    from deeptutor.tools.builtin import QuestionBankTool
    from deeptutor.tools.question_bank import run_question_bank

    async def _run():
        wrong = await run_question_bank(
            action="record",
            question="What is d/dx ln(x)?",
            user_answer="x",
            correct_answer="1/x",
            explanation="Standard derivative.",
            question_type="short_answer",
            is_correct=False,
            category="Calculus",
        )
        assert wrong.ok is True

        correct = await run_question_bank(
            action="record",
            question="What is d/dx e^x?",
            user_answer="e^x",
            correct_answer="e^x",
            explanation="Self-derivative.",
            question_type="short_answer",
            is_correct=True,
            category="Calculus",
        )
        assert correct.ok is True

        tool = QuestionBankTool()
        res_all = await tool.execute(action="list", filter="all", limit=10)
        assert res_all.success is True
        assert "ln(x)" in res_all.content
        assert "e^x" in res_all.content

        res_wrong = await tool.execute(action="list", filter="wrong", limit=10)
        assert res_wrong.success is True
        assert "ln(x)" in res_wrong.content
        assert "e^x" not in res_wrong.content

    asyncio.run(_run())


def test_mastery_assess_same_session_review_schedule(isolated_registry) -> None:
    registry, _, _ = isolated_registry
    built = _call_json(
        registry,
        "mastery_build",
        path_name="Concept Scheduling",
        modules=[
            {
                "id": "M1",
                "name": "Wave Optics",
                "knowledge_points": [
                    {"id": "kp_c", "name": "Coherence Length", "type": "concept"}
                ],
            }
        ],
    )
    pid = built["path_id"]
    _call_json(registry, "mastery_control", action="set_mode", path_id=pid, mode="study")

    fail_res = _call_json(
        registry,
        "mastery_assess",
        path_id=pid,
        knowledge_point_id="kp_c",
        passed=False,
        evidence="Confused temporal and spatial coherence.",
    )
    assert fail_res["ok"] is True
    assert fail_res["mastered"] is False
    fail_due = fail_res["next_review_at"]
    assert fail_due is not None

    pass_res = _call_json(
        registry,
        "mastery_assess",
        path_id=pid,
        knowledge_point_id="kp_c",
        passed=True,
        evidence="Accurately derived coherence length from bandwidth.",
    )
    assert pass_res["ok"] is True
    assert pass_res["mastered"] is True
    pass_due = pass_res["next_review_at"]
    assert pass_due is not None
    assert pass_due <= fail_due
    assert pass_res.get("review_schedule_note")


def test_upstream_rag_functions_are_async_and_kb_add_documents_awaits(
    isolated_registry, monkeypatch, tmp_path: Path
) -> None:
    from deeptutor.knowledge.add_documents import add_documents
    from deeptutor.knowledge.initializer import initialize_knowledge_base

    assert inspect.iscoroutinefunction(initialize_knowledge_base)
    assert inspect.iscoroutinefunction(add_documents)

    registry, _, home = isolated_registry
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-contract-test")
    _call_json(registry, "embedding_config", action="configure", provider="gemini")

    kb_dir = home / "data" / "knowledge_bases" / "rag_add_kb"
    (kb_dir / "raw").mkdir(parents=True, exist_ok=True)
    (kb_dir / "metadata.json").write_text('{"name": "rag_add_kb"}', encoding="utf-8")

    new_doc = tmp_path / "extra.md"
    new_doc.write_text("Fourier optics relates far-field diffraction to FT.", encoding="utf-8")

    with patch("deeptutor.knowledge.add_documents.add_documents", return_value=1) as mock_add:
        res = _call_json(
            registry,
            "kb_add_documents",
            kb_name="rag_add_kb",
            source_paths=[str(new_doc)],
        )
        assert res["ok"] is True
        assert res["backend"] == "rag", f"Unexpected fallback: {res}"
        assert isinstance(res["added_count"], int)
        mock_add.assert_awaited_once()


# ---------------------------------------------------------------------------
# 2. Multi-object isolation & idempotency
# ---------------------------------------------------------------------------


def test_multiple_mastery_paths_profile_isolation(isolated_registry) -> None:
    registry, _, _ = isolated_registry

    a = _call_json(
        registry,
        "mastery_build",
        path_name="Path Alpha",
        modules=[
            {
                "id": "M1",
                "name": "Alpha Mod",
                "knowledge_points": [{"id": "kp_a", "name": "Alpha Concept", "type": "concept"}],
            }
        ],
    )
    b = _call_json(
        registry,
        "mastery_build",
        path_name="Path Beta",
        modules=[
            {
                "id": "M1",
                "name": "Beta Mod",
                "knowledge_points": [{"id": "kp_b", "name": "Beta Concept", "type": "concept"}],
            }
        ],
    )
    pid_a, pid_b = a["path_id"], b["path_id"]
    assert pid_a != pid_b

    # Active path is now Beta; updating Alpha explicitly must not mutate Beta.
    prof_a = _call_json(
        registry,
        "mastery_profile",
        path_id=pid_a,
        prior_knowledge="PhD optics",
        teaching_strategy="teach_first",
    )
    assert prof_a["ok"] is True

    st_a = _call_json(registry, "mastery_status", path_id=pid_a)
    st_b = _call_json(registry, "mastery_status", path_id=pid_b)
    assert st_a["learner_profile"]["prior_knowledge"] == "PhD optics"
    assert st_a["learner_profile"]["teaching_strategy"] == "teach_first"
    assert st_b["learner_profile"] == {}


def test_multiple_pdfs_explicit_material_id_isolation(
    isolated_registry, tmp_path: Path
) -> None:
    registry, _, _ = isolated_registry

    pdf_a = _make_pdf(
        tmp_path / "doc_alpha.pdf",
        ["Alpha unique token ZERNIKE_ALPHA_101 describes circular wavefront polynomials."],
    )
    pdf_b = _make_pdf(
        tmp_path / "doc_beta.pdf",
        ["Beta unique token SEIDEL_BETA_202 describes third-order lens aberrations."],
    )

    open_a = _call_json(registry, "reading_open", file_path=str(pdf_a))
    open_b = _call_json(registry, "reading_open", file_path=str(pdf_b))
    assert open_a["ok"] is True and open_b["ok"] is True
    mid_a = open_a["material"]["material_id"]
    mid_b = open_b["material"]["material_id"]
    assert mid_a != mid_b

    # Active material is now B; explicit queries on A must never leak B and vice versa.
    assert _call_json(registry, "reading_search", material_id=mid_a, query="ZERNIKE_ALPHA_101")["hits"]
    assert _call_json(registry, "reading_search", material_id=mid_a, query="SEIDEL_BETA_202")["hits"] == []
    assert _call_json(registry, "reading_search", material_id=mid_b, query="SEIDEL_BETA_202")["hits"]
    assert _call_json(registry, "reading_search", material_id=mid_b, query="ZERNIKE_ALPHA_101")["hits"] == []

    read_a = _call_json(registry, "reading_read", material_id=mid_a, locators="1")
    read_b = _call_json(registry, "reading_read", material_id=mid_b, locators="1")
    assert "ZERNIKE_ALPHA_101" in read_a["content"] and "SEIDEL_BETA_202" not in read_a["content"]
    assert "SEIDEL_BETA_202" in read_b["content"] and "ZERNIKE_ALPHA_101" not in read_b["content"]

    assert _call_json(
        registry, "reading_verify_quote", material_id=mid_a, locator=1, quote="SEIDEL_BETA_202"
    )["verified"] is False
    assert _call_json(
        registry, "reading_verify_quote", material_id=mid_b, locator=1, quote="ZERNIKE_ALPHA_101"
    )["verified"] is False


def test_mastery_quiz_and_grade_replay_idempotency(isolated_registry) -> None:
    from deeptutor.learning.storage import LearningStore

    registry, _, _ = isolated_registry
    built = _call_json(
        registry,
        "mastery_build",
        path_name="Idempotency Path",
        modules=[
            {
                "id": "M1",
                "name": "Core",
                "knowledge_points": [
                    {"id": "kp_m", "name": "Brewster Angle Formula", "type": "memory"}
                ],
            }
        ],
    )
    pid = built["path_id"]
    _call_json(registry, "mastery_control", action="set_mode", path_id=pid, mode="study")

    q1 = _call_json(
        registry,
        "mastery_quiz",
        path_id=pid,
        knowledge_point_id="kp_m",
        question_type="short",
        prompt="State Brewster's angle formula.",
        expected_answer="arctan(n2/n1)",
        pending_action="retain",
    )
    q2 = _call_json(
        registry,
        "mastery_quiz",
        path_id=pid,
        knowledge_point_id="kp_m",
        question_type="short",
        prompt="State Brewster's angle formula.",
        expected_answer="arctan(n2/n1)",
        pending_action="retain",
    )
    assert q1["ok"] is True and q1["replayed"] is False
    assert q2["ok"] is True and q2["replayed"] is True
    assert q2["question_id"] == q1["question_id"]

    # Grade wrong twice with the same question_id -> second call must replay without double-counting.
    g1 = _call_json(
        registry,
        "mastery_grade",
        path_id=pid,
        question_id=q1["question_id"],
        answer="arcsin(n2/n1)",
    )
    g2 = _call_json(
        registry,
        "mastery_grade",
        path_id=pid,
        question_id=q1["question_id"],
        answer="arcsin(n2/n1)",
    )
    assert g1["ok"] is True and g1["replayed"] is False and g1["question_bank_synced"] is True
    assert g2["ok"] is True and g2["replayed"] is True and g2["question_bank_synced"] is False

    progress = LearningStore().load(pid)
    assert len(progress.quiz_attempts) == 1

    qb = _call_json(registry, "question_bank", action="overview")
    assert qb["ok"] is True
    assert qb["metadata"]["question_bank"]["stats"]["total"] == 1


def test_mastery_quiz_and_grade_accept_request_id_replay(isolated_registry) -> None:
    """Verify mastery_quiz and mastery_grade expose and honor request_id idempotency."""
    from deeptutor.learning.storage import LearningStore

    registry, _, _ = isolated_registry
    quiz_props = registry["mastery_quiz"].input_schema.get("properties", {})
    grade_props = registry["mastery_grade"].input_schema.get("properties", {})
    assert "request_id" in quiz_props, "mastery_quiz schema does not expose request_id"
    assert "request_id" in grade_props, "mastery_grade schema does not expose request_id"

    built = _call_json(
        registry,
        "mastery_build",
        path_name="Request ID Replay Path",
        modules=[
            {
                "id": "M1",
                "name": "Core",
                "knowledge_points": [
                    {"id": "kp_req", "name": "Malus Law", "type": "memory"}
                ],
            }
        ],
    )
    pid = built["path_id"]
    _call_json(registry, "mastery_control", action="set_mode", path_id=pid, mode="study")

    q1 = _call_json(
        registry,
        "mastery_quiz",
        path_id=pid,
        knowledge_point_id="kp_req",
        question_type="short",
        prompt="State Malus's law.",
        expected_answer="I=I0*cos(theta)^2",
        pending_action="retain",
        request_id="req_q_1",
    )
    q2 = _call_json(
        registry,
        "mastery_quiz",
        path_id=pid,
        knowledge_point_id="kp_req",
        question_type="short",
        prompt="State Malus's law.",
        expected_answer="I=I0*cos(theta)^2",
        pending_action="retain",
        request_id="req_q_1",
    )
    assert q1["ok"] is True and q1["replayed"] is False
    assert q2["ok"] is True and q2["replayed"] is True
    assert q2["question_id"] == q1["question_id"]

    g1 = _call_json(
        registry,
        "mastery_grade",
        path_id=pid,
        question_id=q1["question_id"],
        answer="I0*sin(theta)^2",
        request_id="req_g_1",
    )
    g2 = _call_json(
        registry,
        "mastery_grade",
        path_id=pid,
        question_id=q1["question_id"],
        answer="I0*sin(theta)^2",
        request_id="req_g_1",
    )
    assert g1["ok"] is True and g1["replayed"] is False and g1["question_bank_synced"] is True
    assert g2["ok"] is True and g2["replayed"] is True and g2["question_bank_synced"] is False

    progress = LearningStore().load(pid)
    assert len(progress.quiz_attempts) == 1

    qb = _call_json(registry, "question_bank", action="overview")
    assert qb["ok"] is True
    assert qb["metadata"]["question_bank"]["stats"]["total"] == 1


def test_kb_add_documents_duplicates_and_same_name_different_content(
    isolated_registry, tmp_path: Path
) -> None:
    registry, _, _ = isolated_registry
    dir_a = tmp_path / "dir_a"
    dir_b = tmp_path / "dir_b"
    dir_a.mkdir()
    dir_b.mkdir()

    orig = dir_a / "notes.md"
    orig.write_text("Original content ALPHA_UNIQUE_MARKER.", encoding="utf-8")
    dup_renamed = dir_b / "notes_copy.md"
    dup_renamed.write_text("Original content ALPHA_UNIQUE_MARKER.", encoding="utf-8")
    same_name_diff = dir_b / "notes.md"
    same_name_diff.write_text("Updated content BETA_UNIQUE_MARKER.", encoding="utf-8")

    created = _call_json(registry, "kb_create", kb_name="dedup_kb", source_paths=[str(orig)])
    assert created["ok"] is True
    assert created["document_count"] == 1

    add_dup = _call_json(
        registry, "kb_add_documents", kb_name="dedup_kb", source_paths=[str(orig), str(dup_renamed)]
    )
    assert add_dup["ok"] is True
    assert add_dup["added_count"] == 0
    assert set(add_dup["skipped_duplicates"]) == {"notes.md", "notes_copy.md"}

    add_collision = _call_json(
        registry, "kb_add_documents", kb_name="dedup_kb", source_paths=[str(same_name_diff)]
    )
    assert add_collision["ok"] is True
    assert add_collision["added_count"] == 1
    assert add_collision["files"] != ["notes.md"]

    files = _call_json(registry, "kb_files", kb_name="dedup_kb")
    assert files["total"] == 2
    assert _call_json(registry, "kb_search", kb_name="dedup_kb", query="ALPHA_UNIQUE_MARKER")["hits"]
    assert _call_json(registry, "kb_search", kb_name="dedup_kb", query="BETA_UNIQUE_MARKER")["hits"]


# ---------------------------------------------------------------------------
# 3. Dirty PDFs & Windows edge cases
# ---------------------------------------------------------------------------


def test_windows_cjk_and_spaces_pdf_path(isolated_registry, tmp_path: Path) -> None:
    registry, _, _ = isolated_registry
    pdf_path = _make_pdf(
        tmp_path / "测试 资料" / "光学 样张.pdf",
        ["光学自由曲面检测 Fizeau interferometer surface profile."],
    )

    opened = _call_json(registry, "reading_open", file_path=str(pdf_path))
    assert opened["ok"] is True
    mid = opened["material"]["material_id"]

    found = _call_json(registry, "reading_search", material_id=mid, query="自由曲面")
    assert found["ok"] is True and found["hits"]
    read = _call_json(registry, "reading_read", material_id=mid, locators="1")
    assert read["ok"] is True and "Fizeau" in read["content"]

    created = _call_json(registry, "kb_create", kb_name="cjk_space_kb", source_paths=[str(pdf_path)])
    assert created["ok"] is True and created["document_count"] == 1
    kb_hits = _call_json(registry, "kb_search", kb_name="cjk_space_kb", query="自由曲面")
    assert kb_hits["ok"] is True and kb_hits["hits"]


def test_scanned_blank_pdf_warns_instead_of_silent_empty(
    isolated_registry, tmp_path: Path
) -> None:
    registry, _, _ = isolated_registry
    blank_pdf = _make_pdf(tmp_path / "scanned_blank.pdf", ["", ""])

    created = _call_json(registry, "kb_create", kb_name="blank_kb", source_paths=[str(blank_pdf)])
    assert created["ok"] is True

    res = _call_json(registry, "kb_search", kb_name="blank_kb", query="anything")
    assert res["ok"] is True
    assert res["hits"] == []
    assert "scanned_blank.pdf" in res["skipped_non_text_files"]
    assert isinstance(res.get("warning"), str) and res["warning"]

    opened = _call_json(registry, "reading_open", file_path=str(blank_pdf))
    assert isinstance(opened.get("ok"), bool)


def test_encrypted_and_corrupted_pdfs_fail_gracefully(
    isolated_registry, tmp_path: Path
) -> None:
    registry, _, _ = isolated_registry
    enc_pdf = _make_pdf(tmp_path / "encrypted.pdf", ["Secret text"], encrypt=True)
    bad_pdf = tmp_path / "corrupted.pdf"
    bad_pdf.write_bytes(b"%PDF-1.4\nnot-valid-pdf-garbage\x00\xff")

    for target in (enc_pdf, bad_pdf):
        opened = _call_json(registry, "reading_open", file_path=str(target))
        assert opened["ok"] is False
        assert isinstance(opened.get("error"), str) and opened["error"]

    created = _call_json(
        registry, "kb_create", kb_name="dirty_kb", source_paths=[str(enc_pdf), str(bad_pdf)]
    )
    assert created["ok"] is True

    res = _call_json(registry, "kb_search", kb_name="dirty_kb", query="Secret")
    assert res["ok"] is True
    assert res["hits"] == []
    assert set(res["skipped_non_text_files"]) == {"encrypted.pdf", "corrupted.pdf"}
    assert isinstance(res.get("warning"), str) and res["warning"]


def test_heuristic_outline_handles_cjk_roman_and_filters_repeated_headers() -> None:
    header = "1 光学学报 Journal of Optics"
    footer = "2024年第44卷第1期"
    pages = [
        (
            1,
            "\n".join(
                [
                    header,
                    "第一章 绪论",
                    "一、研究背景",
                    "本文研究干涉测量方法与自由曲面",
                    "误差分离技术。",
                    footer,
                ]
            ),
        ),
        (
            2,
            "\n".join(
                [
                    header,
                    "第二章 光学干涉原理",
                    "二、实验方法",
                    "I. Introduction",
                    "II. Methodology",
                    footer,
                ]
            ),
        ),
        (
            3,
            "\n".join(
                [
                    header,
                    "III. Conclusion",
                    "Summary of findings.",
                    footer,
                ]
            ),
        ),
    ]
    store = _FakeUnitStore(pages)
    manifest = SimpleNamespace(material_id="mat_dirty_outline")
    titles = [title for _, _, title in _extract_heuristic_headings(store, manifest)]

    # Repeated running headers/footers must NOT become outline headings.
    assert not any("光学学报" in t for t in titles), f"Repeated header leaked: {titles}"
    assert not any("第44卷" in t for t in titles), f"Repeated footer leaked: {titles}"

    # Expected real headings.
    for expected in (
        "第一章 绪论",
        "第二章 光学干涉原理",
        "一、研究背景",
        "二、实验方法",
        "I. Introduction",
        "II. Methodology",
        "III. Conclusion",
    ):
        assert expected in titles, f"Missing heading {expected!r}; got {titles}"


def test_manifests_have_no_utf8_bom_and_valid_json() -> None:
    for name in ("plugin.json", "mcp_config.json"):
        raw = (PLUGIN_ROOT / name).read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf"), f"{name} must not have UTF-8 BOM"
        parsed = json.loads(raw.decode("utf-8"))
        assert isinstance(parsed, dict)


# ---------------------------------------------------------------------------
# 4. All 32 tools invalid / malformed argument robustness
# ---------------------------------------------------------------------------

_EMPTY_OK_TOOLS = frozenset(
    {
        "mastery_paths",
        "reading_open",
        "memory_read",
        "learning_journal_status",
        "question_bank",
        "notebook",
        "embedding_config",
        "kb_list",
    }
)

_WRONG_TYPE_CASES: dict[str, dict] = {
    "solve_plan": {"analysis": "x", "steps": 12345},
    "solve_finish_step": {"step_id": ["S1"], "summary": "ok"},
    "solve_replan": {"reason": "x", "steps": 12345},
    "mastery_paths": {"unexpected": 1},
    "mastery_build": {"path_name": "P", "modules": [1, 2, 3]},
    "mastery_status": {"path_id": 12345},
    "mastery_profile": {"path_id": "no_such_path", "prior_knowledge": "x"},
    "mastery_quiz": {"knowledge_point_id": "kp", "prompt": "p", "expected_answer": "a", "options": 123},
    "mastery_grade": {"answer": ["A"]},
    "mastery_assess": {"knowledge_point_id": "kp", "passed": "not_a_bool"},
    "mastery_revise": {"action": "commit", "path_id": "no_such_path", "preview_id": "not_an_int"},
    "mastery_control": {"action": "set_mode", "path_id": "no_such_path", "mode": 123},
    "reading_open": {"file_path": 12345},
    "reading_outline": {"material_id": 12345},
    "reading_search": {"material_id": "no_such_mat", "query": "x", "limit": "not_an_int"},
    "reading_read": {"material_id": "no_such_mat", "locators": "1", "max_chars": "not_an_int"},
    "reading_verify_quote": {"material_id": "no_such_mat", "locator": "not_an_int", "quote": "q"},
    "reading_annotate": {"material_id": "no_such_mat", "action": "add", "locator": "bad", "quote": "q"},
    "memory_read": {"unexpected": 1},
    "memory_write": {"op": "add", "text": 12345},
    "learning_journal_status": {"unexpected": 1},
    "learning_journal_update": {"op": "set_mission", "unexpected_kwarg": 1},
    "question_bank": {"action": "list", "limit": "not_an_int"},
    "notebook": {"action": "list_records", "notebook_id": 12345},
    "embedding_config": {"action": "configure", "provider": "gemini", "dimension": "not_an_int"},
    "kb_create": {"kb_name": "bad_kb", "source_paths": 12345},
    "kb_add_documents": {"kb_name": "bad_kb", "source_paths": 12345},
    "kb_list": {"unexpected": 1},
    "kb_files": {"kb_name": "no_such_kb", "limit": "not_an_int"},
    "kb_search": {"kb_name": "no_such_kb", "query": "x", "top_k": "not_an_int"},
    "paper_search": {"query": "x", "max_results": "not_an_int", "followups": 12345},
    "research_primary_source": {"mode": "preprint", "paper": "2307.08691", "pages": "not_a_list"},
}

_NONEXISTENT_ID_CASES: dict[str, dict] = {
    "solve_finish_step": {"session_id": "no_such_solve_999", "step_id": "S1", "summary": "x"},
    "solve_replan": {"session_id": "no_such_solve_999", "reason": "r", "steps": [{"goal": "g"}]},
    "mastery_status": {"path_id": "no_such_path_999"},
    "mastery_profile": {"path_id": "no_such_path_999", "prior_knowledge": "beginner"},
    "mastery_quiz": {
        "path_id": "no_such_path_999",
        "knowledge_point_id": "kp_x",
        "prompt": "p",
        "expected_answer": "a",
    },
    "mastery_grade": {"path_id": "no_such_path_999", "question_id": "q_x", "answer": "a"},
    "mastery_assess": {"path_id": "no_such_path_999", "knowledge_point_id": "kp_x", "passed": True},
    "mastery_revise": {"path_id": "no_such_path_999", "action": "commit", "preview_id": 999},
    "mastery_control": {"path_id": "no_such_path_999", "action": "switch_path"},
    "reading_open": {"material_id": "no_such_mat_999"},
    "reading_outline": {"material_id": "no_such_mat_999"},
    "reading_search": {"material_id": "no_such_mat_999", "query": "test"},
    "reading_read": {"material_id": "no_such_mat_999", "locators": "1"},
    "reading_verify_quote": {"material_id": "no_such_mat_999", "locator": 1, "quote": "q"},
    "reading_annotate": {"material_id": "no_such_mat_999", "action": "list"},
    "notebook": {"action": "read_record", "notebook_id": "no_such_nb_999", "record_id": "r_999"},
    "kb_add_documents": {"kb_name": "no_such_kb_999", "source_paths": [str(PLUGIN_ROOT / "plugin.json")]},
    "kb_search": {"kb_name": "no_such_kb_999", "query": "test"},
}


@pytest.mark.parametrize("tool_name", sorted(EXPECTED_TOOLS))
def test_tool_robustness_against_invalid_inputs(isolated_registry, tool_name: str) -> None:
    registry, _, _ = isolated_registry
    assert len(registry) == 32
    assert tool_name in registry

    # Case A: empty args
    raw_empty = _call_raw(registry, tool_name, {})
    parsed_empty = json.loads(raw_empty)
    assert isinstance(parsed_empty, dict) and isinstance(parsed_empty.get("ok"), bool)
    if tool_name not in _EMPTY_OK_TOOLS:
        assert parsed_empty["ok"] is False, f"{tool_name}({{}}) should fail, got {parsed_empty}"
        assert isinstance(parsed_empty.get("error"), str) and parsed_empty["error"]

    # Case B: wrong types / unexpected kwargs
    wrong_args = _WRONG_TYPE_CASES[tool_name]
    if tool_name not in {"mastery_paths", "memory_read", "learning_journal_status", "kb_list"}:
        raw_wrong = _call_raw(registry, tool_name, wrong_args)
        parsed_wrong = json.loads(raw_wrong)
        assert isinstance(parsed_wrong, dict)
        assert parsed_wrong.get("ok") is False, (
            f"{tool_name}({wrong_args}) should return ok=False, got {parsed_wrong}"
        )
        assert isinstance(parsed_wrong.get("error"), str) and parsed_wrong["error"]

    # Case C: nonexistent IDs
    if tool_name in _NONEXISTENT_ID_CASES:
        bad_id_args = _NONEXISTENT_ID_CASES[tool_name]
        raw_bad_id = _call_raw(registry, tool_name, bad_id_args)
        parsed_bad_id = json.loads(raw_bad_id)
        assert isinstance(parsed_bad_id, dict)
        assert parsed_bad_id.get("ok") is False, (
            f"{tool_name}({bad_id_args}) should return ok=False, got {parsed_bad_id}"
        )
        assert isinstance(parsed_bad_id.get("error"), str) and parsed_bad_id["error"]


# ---------------------------------------------------------------------------
# 5. Corrupted persistent files recovery
# ---------------------------------------------------------------------------


def test_corrupted_journal_json_recovers_gracefully(isolated_registry) -> None:
    registry, _, home = isolated_registry
    init = _call_json(
        registry,
        "learning_journal_update",
        op="set_mission",
        topic="Optics",
        why="Study",
        level="intermediate",
    )
    assert init["ok"] is True

    journal_files = list(home.rglob("*journal*.json"))
    assert journal_files, f"Expected journal json under {home}, found: {list(home.rglob('*'))}"
    for jf in journal_files:
        jf.write_text("{corrupted json", encoding="utf-8")

    st = _call_json(registry, "learning_journal_status")
    assert isinstance(st, dict) and isinstance(st.get("ok"), bool)
    assert st["ok"] is False

    upd = _call_json(
        registry,
        "learning_journal_update",
        op="note_session",
        summary="After corruption",
        next_focus="Verify recovery",
    )
    assert isinstance(upd, dict) and isinstance(upd.get("ok"), bool)


def test_corrupted_kb_metadata_and_config_recover_gracefully(
    isolated_registry, tmp_path: Path
) -> None:
    registry, _, home = isolated_registry
    doc = tmp_path / "good.md"
    doc.write_text("Wavefront aberration polynomial recovery check.", encoding="utf-8")

    created = _call_json(registry, "kb_create", kb_name="corrupt_kb", source_paths=[str(doc)])
    assert created["ok"] is True

    kb_root = home / "data" / "knowledge_bases"
    (kb_root / "corrupt_kb" / "metadata.json").write_text("{corrupted json", encoding="utf-8")
    (kb_root / "kb_config.json").write_text("{corrupted json", encoding="utf-8")

    listed = _call_json(registry, "kb_list")
    assert isinstance(listed, dict) and isinstance(listed.get("ok"), bool)

    files = _call_json(registry, "kb_files", kb_name="corrupt_kb")
    assert isinstance(files, dict) and isinstance(files.get("ok"), bool)

    searched = _call_json(registry, "kb_search", kb_name="corrupt_kb", query="Wavefront")
    assert isinstance(searched, dict) and isinstance(searched.get("ok"), bool)

    added = _call_json(
        registry, "kb_add_documents", kb_name="corrupt_kb", source_paths=[str(doc)]
    )
    assert isinstance(added, dict) and isinstance(added.get("ok"), bool)
