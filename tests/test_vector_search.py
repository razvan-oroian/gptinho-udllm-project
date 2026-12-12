"""Unit tests for PDF extraction, chunking, and ChromaDB vector store."""

import pytest
from pathlib import Path
from src.data.data_validation import validate_chunks, validate_extracted_reports
from src.rag import (
    ExtractedReport,
    TacticalChunk,
    load_all_scouting_pdfs,
    chunk_all_reports,
    recursive_character_split,
    ScoutingVectorStore,
)

TEST_CHROMA_DIR = "data/test_chromadb"


@pytest.fixture(scope="module")
def vector_store():
    vs = ScoutingVectorStore(persist_dir=TEST_CHROMA_DIR, collection_name="test_reports")
    yield vs
    vs.reset()


def test_recursive_character_split():
    text = "Paragraph one explaining tactics.\n\nParagraph two focusing on build-up.\n\nParagraph three on defensive line."
    splits = recursive_character_split(text, chunk_size=80, chunk_overlap=10)
    assert len(splits) >= 2
    assert all(len(s) <= 80 for s in splits)


def test_pdf_extraction_and_chunking():
    reports = load_all_scouting_pdfs("data/raw/scouting_reports")
    assert len(reports) >= 6, "Expected at least 6 generated scouting reports"

    liverpool = next(r for r in reports if r.team == "Liverpool")
    assert liverpool.opponent == "Chelsea"
    assert "Emre Can" in liverpool.full_text

    chunks = chunk_all_reports(reports)
    assert len(chunks) > 0
    assert any("bypass the midfield pivot" in c.text for c in chunks)


def test_vector_store_indexing_and_metadata_prefilter(vector_store):
    reports = load_all_scouting_pdfs("data/raw/scouting_reports")
    chunks = chunk_all_reports(reports)
    count = vector_store.add_chunks(chunks)
    assert count == len(chunks)

    # Search with Liverpool metadata filter
    results = vector_store.search(
        query="bypass the midfield pivot with long passes",
        n_results=2,
        metadata_filter={"team": "Liverpool"},
    )
    assert len(results) > 0
    assert results[0]["metadata"]["team"] == "Liverpool"
    assert "Liverpool" in results[0]["document"]

    # Search with Leicester filter should return Leicester documents
    leicester_res = vector_store.search(
        query="counter attack Mahrez Vardy through balls",
        n_results=2,
        metadata_filter={"team": "Leicester City"},
    )
    assert len(leicester_res) > 0
    assert all(r["metadata"]["team"] == "Leicester City" for r in leicester_res)
    assert any("Mahrez" in r["document"] for r in leicester_res)


def test_fictional_scout_authors_only():
    real_names = [
        "Ian Graham",
        "Steve Walsh",
        "Gilles Grimandi",
        "Paul Mitchell",
        "Piet de Visser",
        "Txiki Begiristain",
    ]
    reports = load_all_scouting_pdfs("data/raw/scouting_reports")
    assert len(reports) >= 6
    for rep in reports:
        for real_name in real_names:
            assert real_name not in rep.scout, f"Found real scout name {real_name} in {rep.source_file}"
            assert real_name not in rep.full_text, f"Found real scout name {real_name} in text of {rep.source_file}"


def test_pdf_and_chunk_validation():
    reports = load_all_scouting_pdfs("data/raw/scouting_reports")
    valid_reports, pdf_report = validate_extracted_reports(reports)
    assert pdf_report.is_valid, f"PDF validation errors: {pdf_report.errors}"
    assert len(valid_reports) == len(reports)

    chunks = chunk_all_reports(valid_reports)
    chunk_report = validate_chunks(chunks)
    assert chunk_report.is_valid, f"Chunk validation errors: {chunk_report.errors}"

    # Invalid report & invalid chunk checks
    bad_report = ExtractedReport(
        source_file="bad.pdf",
        team="Unknown",
        opponent="Chelsea",
        match_date="not-a-date",
        fixture="Unknown",
        scout="Staff",
        full_text="Too short",
        raw_metadata={},
    )
    _, bad_pdf_val = validate_extracted_reports([bad_report])
    assert not bad_pdf_val.is_valid
    assert bad_pdf_val.records_invalid == 1

    bad_chunks = [
        TacticalChunk(chunk_id="dup", text="", metadata={"source": "a.pdf"}),
        TacticalChunk(chunk_id="dup", text="Valid text", metadata={"source": "a.pdf", "team": "Liverpool", "opponent": "Chelsea", "match_date": "2015-10-31", "scout": "Marcus Vance"}),
    ]
    bad_chunk_val = validate_chunks(bad_chunks)
    assert not bad_chunk_val.is_valid
