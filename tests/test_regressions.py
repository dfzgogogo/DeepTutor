"""Zero-token, fast, deterministic regression tests for antigravity-deeptutor.

Covers regressions fixed in commits 593e8b6, 11513fb, and 95256be without any
network calls, LLM calls, or dependencies on external workspace files.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from server.deeptutor_mcp_server import build_tool_registry
from server.knowledge_research_bridge import (
    _copy_raw_files,
    _local_text_search,
    _make_excerpt,
)
from server.reading_bridge import (
    _clean_read_text,
    _clean_title,
    _extract_heuristic_headings,
)
from server.runtime import SessionState, bootstrap_runtime


def _call_json(registry, tool_name: str, **args):
    raw = asyncio.run(registry[tool_name].handler(args))
    return json.loads(raw)


@pytest.fixture()
def isolated_registry(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    bootstrap_runtime(str(tmp_path))
    state = SessionState()
    return build_tool_registry(state), state, tmp_path


class _FakeUnitStore:
    """Minimal in-memory stand-in for ReadingStore.iter_units."""

    def __init__(self, units: list[tuple[int, str]]) -> None:
        self._units = units

    def iter_units(self, _material_id: str):
        yield from self._units


# ---------------------------------------------------------------------------
# 1. mastery_bridge regressions
# ---------------------------------------------------------------------------


def test_mastery_build_and_revise_preserve_and_resolve_prerequisites(
    isolated_registry,
) -> None:
    registry, _, _ = isolated_registry

    built = _call_json(
        registry,
        "mastery_build",
        path_name="Optics Foundations",
        goal="Master diffraction and interferometry",
        modules=[
            {
                "id": "M1",
                "name": "Wave Optics",
                "objective": "Understand phase, interference, and fringe analysis.",
                "knowledge_points": [
                    {
                        "id": "kp_phase",
                        "name": "Optical Phase",
                        "type": "memory",
                        "client_ref": "phase",
                    },
                    {
                        "id": "kp_interf",
                        "name": "Two-Beam Interference",
                        "type": "concept",
                        "client_ref": "interf",
                        "prerequisite_refs": ["phase"],
                    },
                    {
                        "id": "kp_fringe",
                        "name": "Fringe Counting",
                        "type": "procedure",
                        "prerequisite_ids": ["kp_phase"],
                        "prerequisite_refs": ["interf"],
                    },
                ],
            }
        ],
    )
    assert built["ok"] is True
    pid = built["path_id"]

    def _kp_map(status_payload: dict) -> dict[str, dict]:
        return {
            kp["id"]: kp
            for mod in status_payload["map"]["modules"]
            for kp in mod["knowledge_points"]
        }

    kps = _kp_map(built)
    assert kps["kp_interf"]["prerequisite_ids"] == ["kp_phase"]
    assert set(kps["kp_fringe"]["prerequisite_ids"]) == {"kp_phase", "kp_interf"}

    # Preview -> commit revision preserving existing prerequisite_ids AND resolving
    # prerequisite_refs on a newly added KP.
    preview = _call_json(
        registry,
        "mastery_revise",
        path_id=pid,
        action="preview",
        modules=[
            {
                "id": "M1",
                "name": "Wave Optics",
                "objective": "Understand phase, interference, fringes, and phase shifting.",
                "knowledge_points": [
                    {
                        "id": "kp_phase",
                        "name": "Optical Phase",
                        "type": "memory",
                        "client_ref": "phase",
                    },
                    {
                        "id": "kp_interf",
                        "name": "Two-Beam Interference",
                        "type": "concept",
                        "client_ref": "interf",
                        "prerequisite_ids": ["kp_phase"],
                    },
                    {
                        "id": "kp_fringe",
                        "name": "Fringe Counting",
                        "type": "procedure",
                        "prerequisite_ids": ["kp_phase", "kp_interf"],
                    },
                    {
                        "id": "kp_psi",
                        "name": "Phase-Shifting Interferometry",
                        "type": "concept",
                        "prerequisite_refs": ["interf"],
                    },
                ],
            }
        ],
    )
    assert preview["ok"] is True
    preview_id = preview["preview"]["preview_id"]

    committed = _call_json(
        registry,
        "mastery_revise",
        path_id=pid,
        action="commit",
        preview_id=preview_id,
    )
    assert committed["ok"] is True

    after_kps = _kp_map(committed["status"])
    assert after_kps["kp_interf"]["prerequisite_ids"] == ["kp_phase"]
    assert set(after_kps["kp_fringe"]["prerequisite_ids"]) == {"kp_phase", "kp_interf"}
    assert after_kps["kp_psi"]["prerequisite_ids"] == ["kp_interf"]


def test_mastery_quiz_replayed_flag_and_skip_without_open_question(
    isolated_registry,
) -> None:
    registry, _, _ = isolated_registry

    built = _call_json(
        registry,
        "mastery_build",
        path_name="Quiz Regression Path",
        modules=[
            {
                "id": "M1",
                "name": "Basics",
                "knowledge_points": [
                    {
                        "id": "kp_mem",
                        "name": "Snell Law Formula",
                        "type": "memory",
                    },
                    {
                        "id": "kp_con",
                        "name": "Total Internal Reflection",
                        "type": "concept",
                        "prerequisite_ids": ["kp_mem"],
                    },
                ],
            }
        ],
    )
    pid = built["path_id"]
    switched = _call_json(
        registry, "mastery_control", action="set_mode", path_id=pid, mode="study"
    )
    assert switched["ok"] is True

    # skip_question when no question is open must return ok=True, abandoned=False, and note.
    skipped_empty = _call_json(
        registry, "mastery_control", action="skip_question", path_id=pid
    )
    assert skipped_empty["ok"] is True
    assert skipped_empty["abandoned"] is False
    assert isinstance(skipped_empty.get("note"), str) and skipped_empty["note"]

    # Brand-new quiz question must report replayed=False.
    q1 = _call_json(
        registry,
        "mastery_quiz",
        path_id=pid,
        knowledge_point_id="kp_mem",
        question_type="short",
        prompt="State Snell's law relating n1, theta1, n2, theta2.",
        expected_answer="n1*sin(theta1)=n2*sin(theta2)",
    )
    assert q1["ok"] is True
    assert q1["replayed"] is False

    # Passing a qualitative KP whose prerequisite is still unmastered emits warning.
    assessed = _call_json(
        registry,
        "mastery_assess",
        path_id=pid,
        knowledge_point_id="kp_con",
        passed=True,
        evidence="Explained critical angle condition clearly.",
    )
    assert assessed["ok"] is True
    assert assessed["unmastered_prerequisites"]
    assert any(
        item["id"] == "kp_mem" for item in assessed["unmastered_prerequisites"]
    )
    assert "warning" in assessed and "Snell Law Formula" in assessed["warning"]


def test_mastery_profile_error_without_active_path_and_revise_schema(
    isolated_registry,
) -> None:
    registry, _, _ = isolated_registry

    err = _call_json(registry, "mastery_profile", prior_knowledge="beginner")
    assert err["ok"] is False
    assert "mastery_control(action='switch_path'" in err["error"]

    revise_schema = registry["mastery_revise"].input_schema
    kp_props = (
        revise_schema["properties"]["modules"]["items"]["properties"][
            "knowledge_points"
        ]["items"]["properties"]
    )
    assert "prerequisite_ids" in kp_props


# ---------------------------------------------------------------------------
# 2. reading_bridge regressions
# ---------------------------------------------------------------------------


def test_extract_heuristic_headings_filters_noise_and_keeps_cjk_headings() -> None:
    page1 = "\n".join(
        [
            "10.3788/AOS202141.0112001",
            "1 引  言",
            "本文综述了光学自由曲面的检测方法。",
            "various metrology",
            "methods",
            "and",
            "method",
            "were compared in Fig.",
            "1 Typical",
            "optical freeform surface setup.",
            "2 光学自由曲面的高精度检测方法",
            "2.1.1 三坐标测量机法",
        ]
    )
    page2 = "\n".join(
        [
            "3 结束语",
            "总结与展望。",
            "参考文献",
            "1 Wills",
            "2 Thompson",
        ]
    )
    store = _FakeUnitStore([(1, page1), (2, page2)])
    manifest = SimpleNamespace(material_id="mat_test")

    entries = _extract_heuristic_headings(store, manifest)
    titles = [title for _, _, title in entries]

    assert "1 引 言" in titles
    assert "2 光学自由曲面的高精度检测方法" in titles
    assert "2.1.1 三坐标测量机法" in titles
    assert "3 结束语" in titles

    # Rejected noise lines
    assert not any("10.3788" in t for t in titles)
    assert not any(t.lower() in {"methods", "method"} for t in titles)
    assert not any("Typical" in t for t in titles)
    assert not any("Wills" in t or "Thompson" in t for t in titles)


def test_clean_title_and_clean_read_text() -> None:
    assert _clean_title("标题", "optical_freeform_review.pdf") == "optical freeform review"
    assert _clean_title("Untitled", "Zygo_PV_RMS_Spec.pdf") == "Zygo PV RMS Spec"
    assert _clean_title("AN-0040A.qxp", "Zygo_AppNote_0040A.pdf") == "Zygo AppNote 0040A"
    assert _clean_title("Real Paper Title", "file.pdf") == "Real Paper Title"

    raw = "第一行文本。\n \n第二行文本。\n\t\n第三行文本。\n\n\n\n新段落。"
    cleaned = _clean_read_text(raw)
    assert cleaned == "第一行文本。\n第二行文本。\n第三行文本。\n\n新段落。"


def test_reading_verify_quote_and_search_dehyphenation(
    isolated_registry, tmp_path: Path
) -> None:
    registry, _, _ = isolated_registry

    doc = tmp_path / "optics_notes.md"
    lines = [
        "光学自由曲面检测技术能够获得更多的表面形貌信息，",
        "其测量精度往往受\n到环境振动的影响。",
        "",
        "Interferometric testing is widely used be-",
        "cause it measures wavefront errors with Veri-",
        "fire instruments rapidly.",
    ]
    # Add repeated lines so reading_search hits limit truncation deterministically.
    for i in range(5):
        lines.append(f"Repeat metrology entry {i}: wavefront calibration note.")
    doc.write_text("\n".join(lines), encoding="utf-8")

    opened = _call_json(registry, "reading_open", file_path=str(doc))
    assert opened["ok"] is True
    mid = opened["material"]["material_id"]

    # Natural CJK quote with PDF line break removed passes via normalized_match.
    cjk_ok = _call_json(
        registry,
        "reading_verify_quote",
        material_id=mid,
        locator=1,
        quote="其测量精度往往受到环境振动的影响",
    )
    assert cjk_ok["ok"] is True
    assert cjk_ok["verified"] is True
    assert cjk_ok["normalized_match"] is True

    # Altered CJK word ("更多" -> "更少") must be strictly rejected.
    cjk_bad = _call_json(
        registry,
        "reading_verify_quote",
        material_id=mid,
        locator=1,
        quote="光学自由曲面检测技术能够获得更少的表面形貌信息",
    )
    assert cjk_bad["ok"] is True
    assert cjk_bad["verified"] is False

    # Hyphen-wrapped English word ("be-\ncause" -> "because") passes.
    en_ok = _call_json(
        registry,
        "reading_verify_quote",
        material_id=mid,
        locator=1,
        quote="widely used because it measures",
    )
    assert en_ok["ok"] is True
    assert en_ok["verified"] is True
    assert en_ok["normalized_match"] is True

    # reading_search returns total_hits and truncated, and dehyphenated fallback finds Verifire.
    verifire = _call_json(
        registry, "reading_search", material_id=mid, query="Verifire", limit=3
    )
    assert verifire["ok"] is True
    assert verifire["mode"] == "dehyphenated_fallback"
    assert verifire["total_hits"] == 1
    assert verifire["truncated"] is False
    assert verifire["hits"]

    # Multi-page PDF truncation check for total_hits > limit.
    fitz = pytest.importorskip("fitz")
    pdf_path = tmp_path / "multi_page.pdf"
    pdf = fitz.open()
    for pno in range(1, 5):
        page = pdf.new_page()
        page.insert_text((72, 72), f"Page {pno}: wavefront aberration measurement.")
    pdf.save(str(pdf_path))
    pdf.close()

    opened_pdf = _call_json(registry, "reading_open", file_path=str(pdf_path))
    assert opened_pdf["ok"] is True
    pdf_mid = opened_pdf["material"]["material_id"]

    trunc = _call_json(
        registry, "reading_search", material_id=pdf_mid, query="wavefront", limit=2
    )
    assert trunc["ok"] is True
    assert trunc["total_hits"] == 4
    assert trunc["truncated"] is True
    assert len(trunc["hits"]) == 2


# ---------------------------------------------------------------------------
# 3. knowledge_research_bridge regressions
# ---------------------------------------------------------------------------


def test_local_text_search_word_boundary_and_cjk(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "doc.md").write_text(
        "This material exhibits strong birefringence under stress.\n\n"
        "光学自由曲面检测方法概述。",
        encoding="utf-8",
    )

    # ASCII word boundary: "Fizeau fringe" must NOT match "birefringence".
    no_hit = _local_text_search(raw, "Fizeau fringe")
    assert no_hit["hits"] == []

    # CJK substring matching still works.
    cjk_hit = _local_text_search(raw, "自由曲面")
    assert cjk_hit["hits"]
    assert cjk_hit["hits"][0]["source"] == "doc.md"


def test_make_excerpt_centers_around_late_match() -> None:
    para = ("A" * 1100) + " key metric PVr equals 0.12 waves " + ("B" * 300)
    excerpt = _make_excerpt(para, "pvr", ["pvr"], max_len=600)
    assert "PVr" in excerpt
    assert excerpt.startswith("...")
    assert excerpt.endswith("...")
    assert len(excerpt) <= 600


def test_copy_raw_files_sha256_deduplication(tmp_path: Path) -> None:
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    f1 = src_dir / "original.md"
    f2 = src_dir / "duplicate_copy.md"
    f3 = src_dir / "unique.md"
    f1.write_text("identical content bytes", encoding="utf-8")
    f2.write_text("identical content bytes", encoding="utf-8")
    f3.write_text("different content bytes", encoding="utf-8")

    kb_dir = tmp_path / "kb"
    copied, skipped = _copy_raw_files(kb_dir, [f1, f2, f3])
    assert copied == ["original.md", "unique.md"]
    assert skipped == ["duplicate_copy.md"]

    # Second pass skips both already-present files.
    copied2, skipped2 = _copy_raw_files(kb_dir, [f1, f3])
    assert copied2 == []
    assert skipped2 == ["original.md", "unique.md"]


def test_kb_search_short_circuits_without_rag_and_searches_pdf(
    isolated_registry, tmp_path: Path
) -> None:
    fitz = pytest.importorskip("fitz")
    registry, _, home = isolated_registry

    kb_raw = home / "data" / "knowledge_bases" / "optics_kb" / "raw"
    kb_raw.mkdir(parents=True, exist_ok=True)
    pdf_path = kb_raw / "sample.pdf"
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Robust PVr metric evaluates surface quality.")
    doc.save(str(pdf_path))
    doc.close()

    with patch(
        "deeptutor.tools.rag_tool.rag_search",
        new=AsyncMock(side_effect=AssertionError("rag_search must not be called")),
    ) as mock_rag:
        res = _call_json(registry, "kb_search", kb_name="optics_kb", query="PVr")
        assert mock_rag.call_count == 0

    assert res["ok"] is True
    assert res["backend"] == "local_text_fallback"
    assert res["hits"]
    assert res["hits"][0]["citation"] == "[sample.pdf p.1]"


def test_paper_search_truncation_and_rewrite_and_timeout_formatting(
    isolated_registry,
) -> None:
    from deeptutor.core.tool_protocol import ToolResult

    registry, _, _ = isolated_registry

    fake_lit = ToolResult(
        content=json.dumps(
            {
                "papers": [{"arxiv_id": f"2401.0000{i}"} for i in range(5)],
                "comparative_matrix": [{"id": i} for i in range(5)],
                "next_step": "Read the full text with preprint.",
            }
        ),
        success=True,
    )
    with patch(
        "deeptutor.tools.research_tools.ResearchLiteratureTool.execute",
        new=AsyncMock(return_value=fake_lit),
    ):
        out = _call_json(
            registry, "paper_search", query="optical metrology", max_results=2
        )
    assert out["ok"] is True
    assert len(out["papers"]) == 2
    assert len(out["comparative_matrix"]) == 2
    assert "with research_primary_source(mode='preprint')" in out["next_step"]
    assert "with preprint" not in out["next_step"]

    with patch(
        "deeptutor.tools.research_tools.PreprintTool.execute",
        new=AsyncMock(side_effect=TimeoutError()),
    ):
        timeout_out = _call_json(
            registry,
            "research_primary_source",
            mode="preprint",
            paper="2307.08691",
        )
    assert timeout_out["ok"] is False
    assert (
        timeout_out["error"]
        == "TimeoutError: timed out fetching or parsing source"
    )


# ---------------------------------------------------------------------------
# 4. study_assets_bridge regressions
# ---------------------------------------------------------------------------


def test_study_assets_messages_and_question_bank_schema(isolated_registry) -> None:
    registry, _, _ = isolated_registry

    # question_bank schema includes question_type.
    qb_props = registry["question_bank"].input_schema["properties"]
    assert "question_type" in qb_props

    # Recording a correct question says "Recorded 1 question (correct)" and
    # avoids stale UI wording.
    rec = _call_json(
        registry,
        "question_bank",
        action="record",
        question="What is 2 + 2?",
        user_answer="4",
        correct_answer="4",
        explanation="Basic arithmetic.",
        question_type="choice",
        is_correct=True,
        category="Math",
    )
    assert rec["ok"] is True
    assert "Recorded 1 question (correct)" in rec["content"]
    assert "wrong question" not in rec["content"]
    assert "Learning Space → Question Bank" not in rec["content"]

    # memory_read empty state mentions memory_write and NOT "Memory page".
    mem_empty = _call_json(registry, "memory_read")
    assert mem_empty["ok"] is True
    assert "memory_write" in mem_empty["content"]
    assert "Memory page" not in mem_empty["content"]

    # learning_journal_status empty state mentions learning_journal_update
    # and NOT stale "learning_update" or "Guided Learning".
    journal_empty = _call_json(registry, "learning_journal_status")
    assert journal_empty["ok"] is True
    assert "learning_journal_update" in journal_empty["content"]
    assert "learning_update" not in journal_empty["content"]
    assert "Guided Learning" not in journal_empty["content"]

    # Populated state also avoids stale names.
    _call_json(
        registry,
        "learning_journal_update",
        op="set_mission",
        topic="Optical Metrology",
        why="Build intuition",
        level="intermediate",
    )
    journal_full = _call_json(registry, "learning_journal_status")
    assert journal_full["ok"] is True
    assert "learning_update" not in journal_full["content"]
    assert "Guided Learning" not in journal_full["content"]


# ---------------------------------------------------------------------------
# 5. Static Skill/Rule Tool-Name Contract Test
# ---------------------------------------------------------------------------


def test_docs_cite_only_registered_tool_names() -> None:
    registry = build_tool_registry(SessionState())
    registered = set(registry)

    doc_files = [PLUGIN_ROOT / "rules" / "AGENTS.md"] + sorted(
        (PLUGIN_ROOT / "skills").glob("*/SKILL.md")
    )
    assert len(doc_files) == 8

    stale_tools = {"learning_update", "google_search"}
    tool_ref_pattern = re.compile(
        r"\b("
        r"(?:solve|mastery|reading|kb|memory|learning_journal)_[a-z_]+"
        r"|embedding_config"
        r"|paper_search"
        r"|research_primary_source"
        r"|question_bank"
        r"|notebook"
        r"|learning_update"
        r"|google_search"
        r")\b"
    )

    unknown_refs: list[str] = []
    stale_refs: list[str] = []

    for doc in doc_files:
        text = doc.read_text(encoding="utf-8")
        rel = doc.relative_to(PLUGIN_ROOT).as_posix()
        for span in re.findall(r"`([^`\n]+)`", text):
            for name in tool_ref_pattern.findall(span):
                if name in stale_tools:
                    stale_refs.append(f"{rel}: {name}")
                elif name not in registered:
                    unknown_refs.append(f"{rel}: {name}")

    assert not stale_refs, f"Stale tool names found in docs: {stale_refs}"
    assert not unknown_refs, f"Unregistered tool names found in docs: {unknown_refs}"
