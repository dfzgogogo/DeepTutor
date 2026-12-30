"""Unit, integration, and stdio MCP E2E tests for plugins/antigravity-deeptutor."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
import yaml
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SERVER_SCRIPT = PLUGIN_ROOT / "server" / "deeptutor_mcp_server.py"

if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from server.deeptutor_mcp_server import build_tool_registry
from server.runtime import SessionState, bootstrap_runtime, resolve_runtime_home

EXPECTED_SKILLS = [
    "ask-questions",
    "chat",
    "deep-question",
    "deep-research",
    "deep-solve",
    "immersive-reading",
    "mastery-path",
]

EXPECTED_TOOLS = {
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
}


def _call_json(registry, tool_name: str, **args):
    import asyncio

    raw = asyncio.run(registry[tool_name].handler(args))
    return json.loads(raw)


# ---------------------------------------------------------------------------
# 1. Plugin Manifest, Discovery, Rule & Skills Spec Validation
# ---------------------------------------------------------------------------


def test_plugin_manifest_and_discovery_config() -> None:
    plugin_json = json.loads((PLUGIN_ROOT / "plugin.json").read_text(encoding="utf-8"))
    assert plugin_json["name"] == "antigravity-deeptutor"
    assert plugin_json["version"]
    assert plugin_json["description"]
    assert (PLUGIN_ROOT / plugin_json["logo"]).is_file()
    assert SERVER_SCRIPT.is_file()

    mcp_config = json.loads(
        (PLUGIN_ROOT / "mcp_config.json").read_text(encoding="utf-8")
    )
    dt = mcp_config["mcpServers"]["deeptutor"]
    assert dt["command"] == "python3"
    assert "${PLUGIN_ROOT}/server/deeptutor_mcp_server.py" in dt["args"]
    assert dt["env"]["DEEPTUTOR_HOME"] == "${PLUGIN_DATA}"

    assert (PLUGIN_ROOT / "requirements.txt").is_file()
    assert (PLUGIN_ROOT / "install.sh").is_file()


def test_rules_and_seven_skills_frontmatter() -> None:
    agents_md = PLUGIN_ROOT / "rules" / "AGENTS.md"
    raw = agents_md.read_bytes()
    assert 0 < len(raw) < 24_000
    text = raw.decode("utf-8")

    found_skills = sorted(
        p.name for p in (PLUGIN_ROOT / "skills").iterdir() if p.is_dir()
    )
    assert found_skills == EXPECTED_SKILLS

    for skill in EXPECTED_SKILLS:
        assert skill in text, f"rules/AGENTS.md must route to skill {skill}"
        skill_md = (PLUGIN_ROOT / "skills" / skill / "SKILL.md").read_text(
            encoding="utf-8"
        )
        assert skill_md.startswith("---\n")
        _, frontmatter, body = skill_md.split("---", 2)
        meta = yaml.safe_load(frontmatter)
        assert meta["name"] == skill
        assert (
            isinstance(meta["description"], str)
            and len(meta["description"].strip()) > 20
        )
        assert len(body.strip()) > 200


def test_resolve_runtime_home_ignores_unexpanded_placeholder(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DEEPTUTOR_HOME", "${PLUGIN_DATA}")
    fallback = resolve_runtime_home()
    assert "${" not in str(fallback)
    assert fallback == (Path.home() / ".deeptutor").resolve()

    explicit = resolve_runtime_home(str(tmp_path / "custom"))
    assert explicit == (tmp_path / "custom").resolve()


# ---------------------------------------------------------------------------
# 2. Bridge Unit & Integration Tests (isolated in tmp_path)
# ---------------------------------------------------------------------------


@pytest.fixture()
def isolated_registry(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    bootstrap_runtime(str(tmp_path))
    state = SessionState()
    return build_tool_registry(state), state, tmp_path


def test_solve_bridge_lifecycle_and_replan_budget(isolated_registry) -> None:
    registry, _, _ = isolated_registry
    assert set(registry) == EXPECTED_TOOLS

    plan = _call_json(
        registry,
        "solve_plan",
        analysis="Factor quadratic and verify roots.",
        steps=[{"goal": "Factor polynomial"}, {"goal": "Verify roots"}],
    )
    assert plan["ok"] is True
    sid = plan["session_id"]
    assert plan["next"]["id"] == "S1"

    s1 = _call_json(
        registry,
        "solve_finish_step",
        session_id=sid,
        step_id="S1",
        summary="(x-2)(x+2)=0",
    )
    assert s1["ok"] is True
    assert s1["all_done"] is False
    assert s1["next"]["id"] == "S2"

    # Replan budget: max 2 replans allowed, 3rd must fail
    r1 = _call_json(
        registry,
        "solve_replan",
        session_id=sid,
        reason="Try completing the square",
        steps=[{"goal": "Complete square"}],
    )
    assert r1["ok"] is True
    r2 = _call_json(
        registry,
        "solve_replan",
        session_id=sid,
        reason="Try quadratic formula",
        steps=[{"goal": "Apply formula"}],
    )
    assert r2["ok"] is True
    r3 = _call_json(
        registry,
        "solve_replan",
        session_id=sid,
        reason="One too many",
        steps=[{"goal": "Should fail"}],
    )
    assert r3["ok"] is False
    assert r3["status"] == "budget_exhausted"

    done = _call_json(
        registry,
        "solve_finish_step",
        session_id=sid,
        step_id="S1",
        summary="x = ±2 verified",
    )
    assert done["ok"] is True
    assert done["all_done"] is True


def test_mastery_bridge_full_deterministic_flow(isolated_registry) -> None:
    registry, _, _ = isolated_registry

    built = _call_json(
        registry,
        "mastery_build",
        path_name="Linear Algebra Basics",
        goal="Master vectors and eigenvalues",
        modules=[
            {
                "id": "M1",
                "name": "Core Foundations",
                "objective": "Compute dot products and explain orthogonality.",
                "knowledge_points": [
                    {
                        "id": "kp_dot",
                        "name": "Dot Product Formula",
                        "type": "memory",
                        "client_ref": "dot",
                    },
                    {
                        "id": "kp_orth",
                        "name": "Geometric Meaning of Orthogonality",
                        "type": "concept",
                        "prerequisite_refs": ["dot"],
                    },
                ],
            }
        ],
    )
    assert built["ok"] is True
    pid = built["path_id"]
    assert built["mode"] == "outline"
    assert built["intake_needed"] is True

    profile = _call_json(
        registry,
        "mastery_profile",
        path_id=pid,
        prior_knowledge="High school algebra",
        teaching_strategy="teach_first",
    )
    assert profile["ok"] is True
    assert profile["learner_profile"]["teaching_strategy"] == "teach_first"

    # Quiz must be rejected in outline mode
    blocked = _call_json(
        registry,
        "mastery_quiz",
        path_id=pid,
        knowledge_point_id="kp_dot",
        question_type="choice",
        prompt="For u=(1,2) and v=(3,-1), what is u·v?",
        options={"A": "1", "B": "5", "C": "-1", "D": "3"},
        expected_answer="A",
    )
    assert blocked["ok"] is False
    assert "outline" in blocked["error"].lower()

    # Switch to study mode and quiz
    switched = _call_json(
        registry, "mastery_control", action="set_mode", path_id=pid, mode="study"
    )
    assert switched["ok"] is True
    assert switched["mode"] == "study"

    q1 = _call_json(
        registry,
        "mastery_quiz",
        path_id=pid,
        knowledge_point_id="kp_dot",
        question_type="choice",
        prompt="For u=(1,2) and v=(3,-1), what is u·v?",
        options={"A": "1", "B": "5", "C": "-1", "D": "3"},
        expected_answer="A",
        explanation="1*3 + 2*(-1) = 1.",
    )
    assert q1["ok"] is True
    assert "expected_answer" not in q1

    # Wrong answer syncs to question bank
    wrong = _call_json(
        registry,
        "mastery_grade",
        path_id=pid,
        question_id=q1["question_id"],
        answer="B",
    )
    assert wrong["ok"] is True
    assert wrong["is_correct"] is False
    assert wrong["mastered"] is False
    assert wrong["question_bank_synced"] is True

    # Correct answer advances quantitative gate
    q2 = _call_json(
        registry,
        "mastery_quiz",
        path_id=pid,
        knowledge_point_id="kp_dot",
        question_type="short",
        prompt="Compute (2,3)·(4,1).",
        expected_answer="11",
        explanation="2*4 + 3*1 = 11.",
    )
    assert q2["ok"] is True
    right = _call_json(
        registry,
        "mastery_grade",
        path_id=pid,
        question_id=q2["question_id"],
        answer="11",
    )
    assert right["ok"] is True
    assert right["is_correct"] is True

    # Qualitative assessment (fail then pass)
    fail_eval = _call_json(
        registry,
        "mastery_assess",
        path_id=pid,
        knowledge_point_id="kp_orth",
        passed=False,
        evidence="Mentioned perpendicularity without dot product = 0.",
    )
    assert fail_eval["ok"] is True
    assert fail_eval["mastered"] is False

    pass_eval = _call_json(
        registry,
        "mastery_assess",
        path_id=pid,
        knowledge_point_id="kp_orth",
        passed=True,
        evidence="Explained zero projection and 90-degree angle.",
    )
    assert pass_eval["ok"] is True
    assert pass_eval["mastered"] is True

    # Atomic preview -> commit outline revision
    preview = _call_json(
        registry,
        "mastery_revise",
        path_id=pid,
        action="preview",
        modules=[
            {
                "id": "M1",
                "name": "Core Foundations",
                "objective": "Compute dot products, orthogonality, and norms.",
                "knowledge_points": [
                    {"id": "kp_dot", "name": "Dot Product Formula", "type": "memory"},
                    {
                        "id": "kp_orth",
                        "name": "Geometric Meaning of Orthogonality",
                        "type": "concept",
                    },
                    {
                        "id": "kp_norm",
                        "name": "Euclidean Vector Norm",
                        "type": "procedure",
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
    assert committed["receipt"]["preview_id"] == preview_id

    # Paths listing + defer objective + skip question
    paths = _call_json(registry, "mastery_paths")
    assert paths["ok"] is True
    assert any(p["path_id"] == pid for p in paths["paths"])

    deferred = _call_json(
        registry,
        "mastery_control",
        action="defer_objective",
        path_id=pid,
        knowledge_point_id="kp_norm",
        note="Come back later",
    )
    assert deferred["ok"] is True

    q3 = _call_json(
        registry,
        "mastery_quiz",
        path_id=pid,
        knowledge_point_id="kp_dot",
        question_type="short",
        prompt="Compute (1,0)·(0,1).",
        expected_answer="0",
    )
    assert q3["ok"] is True
    skipped = _call_json(
        registry, "mastery_control", action="skip_question", path_id=pid
    )
    assert skipped["ok"] is True
    assert skipped["abandoned"] is True


def test_reading_bridge_ingest_search_verify_and_annotate(
    isolated_registry, tmp_path: Path
) -> None:
    registry, _, _ = isolated_registry
    doc = tmp_path / "sample_notes.md"
    doc.write_text(
        "# Attention Overview\n\n"
        "Scaled dot-product attention divides queries and keys by sqrt(d_k).\n\n"
        "## Multi-Head Mechanism\n\n"
        "Multi-head attention projects queries, keys, and values into h subspaces.\n",
        encoding="utf-8",
    )

    opened = _call_json(registry, "reading_open", file_path=str(doc))
    assert opened["ok"] is True
    mid = opened["material"]["material_id"]

    outline = _call_json(registry, "reading_outline", material_id=mid)
    assert outline["ok"] is True
    assert "Attention Overview" in outline["outline"]

    found = _call_json(registry, "reading_search", material_id=mid, query="subspaces")
    assert found["ok"] is True
    assert found["hits"]
    hit_loc = found["hits"][0]["locator"]

    read = _call_json(registry, "reading_read", material_id=mid, locators=str(hit_loc))
    assert read["ok"] is True
    assert "h subspaces" in read["content"]

    exact = _call_json(
        registry,
        "reading_verify_quote",
        material_id=mid,
        locator=hit_loc,
        quote="projects queries, keys, and values into h subspaces",
    )
    assert exact["ok"] is True
    assert exact["verified"] is True

    fake = _call_json(
        registry,
        "reading_verify_quote",
        material_id=mid,
        locator=1,
        quote="nonexistent fabricated sentence xyz",
    )
    assert fake["ok"] is True
    assert fake["verified"] is False

    # Reject hallucinated annotation
    bad_ann = _call_json(
        registry,
        "reading_annotate",
        action="add",
        material_id=mid,
        locator=1,
        quote="nonexistent fabricated sentence xyz",
        note="Should fail",
    )
    assert bad_ann["ok"] is False

    good_ann = _call_json(
        registry,
        "reading_annotate",
        action="add",
        material_id=mid,
        locator=hit_loc,
        quote="projects queries, keys, and values into h subspaces",
        note="Key intuition",
        color="blue",
    )
    assert good_ann["ok"] is True
    ann_id = good_ann["annotation"]["annotation_id"]

    listed = _call_json(registry, "reading_annotate", action="list", material_id=mid)
    assert listed["count"] == 1
    deleted = _call_json(
        registry,
        "reading_annotate",
        action="delete",
        material_id=mid,
        annotation_id=ann_id,
    )
    assert deleted["ok"] is True
    assert deleted["deleted"] is True


def test_study_assets_bridge_memory_journal_qb_notebook(isolated_registry) -> None:
    registry, _, _ = isolated_registry

    # Memory write + dedup + read
    m1 = _call_json(
        registry, "memory_write", op="add", text="Prefer concise Python examples."
    )
    assert m1["ok"] is True
    m2 = _call_json(
        registry, "memory_write", op="add", text="Prefer concise Python examples."
    )
    assert m2["ok"] is True
    assert m2["metadata"]["deduplicated"] is True
    mread = _call_json(registry, "memory_read")
    assert mread["ok"] is True
    assert "concise Python examples" in mread["content"]

    # Learning journal
    j1 = _call_json(
        registry,
        "learning_journal_update",
        op="set_mission",
        topic="Transformers",
        why="Understand attention mechanics",
        level="intermediate",
    )
    assert j1["ok"] is True
    j2 = _call_json(
        registry,
        "learning_journal_update",
        op="note_session",
        summary="Covered scaled dot-product",
        next_focus="Positional encodings",
    )
    assert j2["ok"] is True
    j3 = _call_json(
        registry,
        "learning_journal_update",
        op="add_record",
        title="Scaling factor",
        insight="Divide by sqrt(d_k) to prevent vanishing softmax gradients.",
    )
    assert j3["ok"] is True
    jstatus = _call_json(registry, "learning_journal_status")
    assert jstatus["ok"] is True
    assert "Transformers" in jstatus["content"]

    # Question bank
    rec = _call_json(
        registry,
        "question_bank",
        action="record",
        question="What is the derivative of sin(x)?",
        user_answer="-cos(x)",
        correct_answer="cos(x)",
        explanation="d/dx sin(x) = cos(x).",
        is_correct=False,
        category="Calculus",
    )
    assert rec["ok"] is True
    qb_list = _call_json(registry, "question_bank", action="list", filter="wrong")
    assert qb_list["ok"] is True
    assert "sin(x)" in qb_list["content"]

    # Notebook
    nb = _call_json(
        registry,
        "notebook",
        action="create_notebook",
        name="ML Study Notes",
        description="Core takeaways",
    )
    assert nb["ok"] is True
    nid = nb["notebook"]["id"]
    appended = _call_json(
        registry,
        "notebook",
        action="append_note",
        notebook_id=nid,
        title="RoPE Note",
        content="Rotary embeddings encode relative positions.",
    )
    assert appended["ok"] is True
    rid = appended["record_id"]
    read_rec = _call_json(
        registry, "notebook", action="read_record", notebook_id=nid, record_id=rid
    )
    assert read_rec["ok"] is True
    assert "Rotary embeddings" in json.dumps(read_rec["record"])
    edited = _call_json(
        registry,
        "notebook",
        action="edit_note",
        notebook_id=nid,
        record_id=rid,
        title="RoPE Updated",
        note="Reviewed",
    )
    assert edited["ok"] is True


def test_knowledge_and_research_bridge(isolated_registry) -> None:
    registry, _, home = isolated_registry
    kb_raw = home / "data" / "knowledge_bases" / "demo_kb" / "raw"
    kb_raw.mkdir(parents=True, exist_ok=True)
    (kb_raw / "notes.md").write_text(
        "Gradient clipping prevents exploding gradients during RNN training.\n\n"
        "Layer normalization stabilizes activations across features.",
        encoding="utf-8",
    )

    kbs = _call_json(registry, "kb_list")
    assert kbs["ok"] is True
    assert any(row["name"] == "demo_kb" for row in kbs["knowledge_bases"])

    files = _call_json(registry, "kb_files", kb_name="demo_kb")
    assert files["ok"] is True
    assert files["total"] == 1

    # Local fallback triggers cleanly when vector RAG deps/index are absent
    hits = _call_json(
        registry, "kb_search", kb_name="demo_kb", query="exploding gradients"
    )
    assert hits["ok"] is True
    assert hits["backend"] == "local_text_fallback"
    assert hits["hits"][0]["source"] == "notes.md"

    # Mock paper_search & research_primary_source (no external network access)
    from deeptutor.core.tool_protocol import ToolResult

    fake_lit = ToolResult(
        content=json.dumps(
            {
                "papers": [
                    {
                        "arxiv_id": "2307.08691",
                        "title": "FlashAttention-2",
                    }
                ]
            }
        ),
        success=True,
    )
    with patch(
        "deeptutor.tools.research_tools.ResearchLiteratureTool.execute",
        new=AsyncMock(return_value=fake_lit),
    ):
        papers = _call_json(
            registry, "paper_search", query="FlashAttention-2", max_results=5
        )
        assert papers["ok"] is True
        assert papers["papers"][0]["arxiv_id"] == "2307.08691"

    fake_preprint = ToolResult(
        content=json.dumps({"paper": "2307.08691", "pages": 1}), success=True
    )
    with patch(
        "deeptutor.tools.research_tools.PreprintTool.execute",
        new=AsyncMock(return_value=fake_preprint),
    ):
        preprint = _call_json(
            registry,
            "research_primary_source",
            mode="preprint",
            paper="2307.08691",
            pages=[1],
        )
        assert preprint["ok"] is True
        assert preprint["paper"] == "2307.08691"


def test_embedding_config_and_kb_creation_lifecycle(
    isolated_registry, monkeypatch, tmp_path: Path
) -> None:
    registry, _, home = isolated_registry

    # Initially unconfigured
    st0 = _call_json(registry, "embedding_config", action="status")
    assert st0["ok"] is True
    assert st0["embedding"]["configured"] is False

    # Configure Google AI Studio Gemini Free Tier (env-only secret hygiene)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    cfg = _call_json(
        registry, "embedding_config", action="configure", provider="gemini"
    )
    assert cfg["ok"] is True
    assert cfg["embedding"]["provider"] == "gemini"
    assert cfg["embedding"]["model"] == "gemini-embedding-001"
    assert cfg["embedding"]["dimension"] == 768
    assert cfg["embedding"]["api_key_env"] == "GEMINI_API_KEY"
    assert cfg["embedding"]["api_key_present"] is False
    assert cfg["embedding"]["ready_for_rag"] is False

    # Setting GEMINI_API_KEY in env marks RAG ready without writing key to disk
    monkeypatch.setenv("GEMINI_API_KEY", "test-fake-gemini-key-not-saved")
    st1 = _call_json(registry, "embedding_config", action="status")
    assert st1["embedding"]["api_key_present"] is True
    assert st1["embedding"]["ready_for_rag"] is True
    catalog_text = (
        home / "data" / "user" / "settings" / "model_catalog.json"
    ).read_text(encoding="utf-8")
    assert "test-fake-gemini-key-not-saved" not in catalog_text

    # Prepare local source docs
    src_dir = tmp_path / "study_docs"
    src_dir.mkdir()
    (src_dir / "lecture1.md").write_text(
        "Backpropagation applies the chain rule efficiently across layers.",
        encoding="utf-8",
    )
    extra_doc = tmp_path / "lecture2.md"
    extra_doc.write_text(
        "Adam combines momentum with adaptive per-parameter learning rates.",
        encoding="utf-8",
    )

    # Mocked vector RAG creation path when Gemini embedding is ready
    with patch(
        "deeptutor.knowledge.initializer.initialize_knowledge_base",
        return_value=True,
    ) as mock_init:
        created_rag = _call_json(
            registry,
            "kb_create",
            kb_name="ml_rag_kb",
            source_paths=[str(src_dir)],
            mode="rag",
        )
        assert created_rag["ok"] is True
        assert created_rag["backend"] == "rag"
        assert created_rag["embedding"]["provider"] == "gemini"
        mock_init.assert_awaited_once()

    # Clear embedding -> auto mode creates lightweight raw_only KB usable immediately
    cleared = _call_json(registry, "embedding_config", action="clear")
    assert cleared["ok"] is True
    assert cleared["embedding"]["configured"] is False

    created_raw = _call_json(
        registry,
        "kb_create",
        kb_name="ml_raw_kb",
        source_paths=[str(src_dir)],
    )
    assert created_raw["ok"] is True
    assert created_raw["backend"] == "raw_only"

    added = _call_json(
        registry,
        "kb_add_documents",
        kb_name="ml_raw_kb",
        source_paths=[str(extra_doc)],
    )
    assert added["ok"] is True
    assert added["added_count"] == 1

    hits = _call_json(
        registry, "kb_search", kb_name="ml_raw_kb", query="adaptive per-parameter"
    )
    assert hits["ok"] is True
    assert hits["hits"][0]["source"] == "lecture2.md"

    # Local Ollama requires no API key
    ollama = _call_json(
        registry, "embedding_config", action="configure", provider="ollama"
    )
    assert ollama["ok"] is True
    assert ollama["embedding"]["ready_for_rag"] is True


# ---------------------------------------------------------------------------
# 3. End-to-End Stdio MCP Protocol Test
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_stdio_mcp_server_end_to_end(tmp_path: Path) -> None:
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(SERVER_SCRIPT), "--home", str(tmp_path)],
    )
    async with (
        stdio_client(params) as (read, write),
        ClientSession(read, write) as session,
    ):
        init_result = await session.initialize()
        assert init_result.serverInfo.name == "deeptutor"

        listed = await session.list_tools()
        names = {tool.name for tool in listed.tools}
        assert names == EXPECTED_TOOLS
        for tool in listed.tools:
            assert tool.inputSchema.get("type") == "object"

        solve_res = await session.call_tool(
            "solve_plan",
            {
                "analysis": "Check 2+2",
                "steps": [{"goal": "Add numbers"}],
            },
        )
        solve_data = json.loads(solve_res.content[0].text)
        assert solve_data["ok"] is True

        mem_w = await session.call_tool(
            "memory_write",
            {"op": "add", "text": "Use step-by-step derivations."},
        )
        assert json.loads(mem_w.content[0].text)["ok"] is True

        mem_r = await session.call_tool("memory_read", {})
        assert (
            "step-by-step derivations" in json.loads(mem_r.content[0].text)["content"]
        )

        built = await session.call_tool(
            "mastery_build",
            {
                "path_name": "E2E Topic",
                "modules": [
                    {
                        "name": "Intro",
                        "knowledge_points": [
                            {"name": "First Concept", "type": "concept"}
                        ],
                    }
                ],
            },
        )
        built_data = json.loads(built.content[0].text)
        assert built_data["ok"] is True

        status = await session.call_tool(
            "mastery_status", {"path_id": built_data["path_id"]}
        )
        assert json.loads(status.content[0].text)["path_name"] == "E2E Topic"

        doc = tmp_path / "e2e.md"
        doc.write_text(
            "# Chapter 1\n\nExact E2E verification sentence.\n", encoding="utf-8"
        )
        opened = await session.call_tool("reading_open", {"file_path": str(doc)})
        assert json.loads(opened.content[0].text)["ok"] is True
