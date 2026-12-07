import json
import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError

from agentic_rag_platform.api import QueryRequest
from agentic_rag_platform.ingestion.service import _vector_id, load_documents
from agentic_rag_platform.retrieval.graph import (
    ProductionAgentGraph,
    parse_critic_verdict,
)


class CriticVerdictTests(unittest.TestCase):
    def test_accepts_complete_structured_verdict(self):
        verdict = {
            "groundedness": True,
            "relevance": True,
            "insufficient_evidence": False,
            "unsupported_claims": [],
        }

        self.assertEqual(parse_critic_verdict(json.dumps(verdict)), verdict)

    def test_rejects_malformed_or_incomplete_verdict(self):
        verdict = parse_critic_verdict('{"groundedness": true}')

        self.assertFalse(verdict["groundedness"])
        self.assertTrue(verdict["insufficient_evidence"])

    def test_accepts_fenced_verdict_with_empty_evidence_array(self):
        verdict = parse_critic_verdict(
            """```json
            {
              "groundedness": true,
              "relevance": true,
              "insufficient_evidence": [],
              "unsupported_claims": []
            }
            ```"""
        )

        self.assertEqual(
            verdict,
            {
                "groundedness": True,
                "relevance": True,
                "insufficient_evidence": False,
                "unsupported_claims": [],
            },
        )

    def test_graph_routes_valid_retry_and_exhausted_verdicts(self):
        graph = ProductionAgentGraph.__new__(ProductionAgentGraph)
        graph.max_rewrites = 1
        valid = {
            "critic_verdict": {
                "groundedness": True,
                "relevance": True,
                "insufficient_evidence": False,
                "unsupported_claims": [],
            },
            "loop_count": 0,
        }
        failed = {
            "critic_verdict": {
                "groundedness": False,
                "relevance": True,
                "insufficient_evidence": False,
                "unsupported_claims": ["unsupported date"],
            },
            "loop_count": 0,
        }

        self.assertEqual(graph.route_after_critic(valid), "valid")
        self.assertEqual(graph.route_after_critic(failed), "retry")
        self.assertEqual(graph.route_after_critic({**failed, "loop_count": 1}), "invalid")


class StableIngestionIdTests(unittest.TestCase):
    def test_chunk_ids_are_stable_and_content_sensitive(self):
        first = _vector_id("document-id", "version", 0, "chunk text")
        repeated = _vector_id("document-id", "version", 0, "chunk text")
        changed = _vector_id("document-id", "version", 0, "updated chunk")

        self.assertEqual(first, repeated)
        self.assertNotEqual(first, changed)

    def test_identical_source_documents_are_deduplicated(self):
        with tempfile.TemporaryDirectory() as directory:
            data_dir = Path(directory)
            (data_dir / "first.txt").write_text("same document", encoding="utf-8")
            (data_dir / "copy.txt").write_text("same document", encoding="utf-8")

            documents = load_documents(data_dir)

        self.assertEqual(len(documents), 1)


class QueryValidationTests(unittest.TestCase):
    def test_strips_query_and_rejects_blank_or_oversized_input(self):
        self.assertEqual(QueryRequest(query="  portfolio question  ").query, "portfolio question")

        with self.assertRaises(ValidationError):
            QueryRequest(query="   ")
        with self.assertRaises(ValidationError):
            QueryRequest(query="q" * 4001)


if __name__ == "__main__":
    unittest.main()
