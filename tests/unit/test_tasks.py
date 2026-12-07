import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
from pydantic import TypeAdapter, ValidationError

from agentic_rag_platform.api import app
from agentic_rag_platform.application.workflows import (
    TaskExecutionError,
    TaskWorkflowRegistry,
    WorkflowMode,
    build_task_registry,
    render_markdown,
)
from agentic_rag_platform.domain.tasks import (
    CompareTask,
    ExtractTask,
    RetrieveAnswerResult,
    RetrieveAnswerTask,
    TaskRequest,
    TaskResponse,
)
from agentic_rag_platform.ingestion.service import promote_staged_namespace
from agentic_rag_platform.storage.active_namespace import ActiveNamespaceStore
from agentic_rag_platform.storage.request_metrics import (
    initialize_metrics_store,
    read_dashboard_metrics,
)


class FakeIndex:
    def __init__(self, vector_count):
        self.vector_count = vector_count

    def describe_index_stats(self):
        return SimpleNamespace(
            namespaces={
                "staging": SimpleNamespace(vector_count=self.vector_count),
            }
        )


class TaskSchemaTests(unittest.TestCase):
    def test_task_request_is_discriminated_and_rejects_duplicate_fields(self):
        adapter = TypeAdapter(TaskRequest)
        request = adapter.validate_python(
            {
                "task_type": "retrieve_answer",
                "query": "  Find the decision  ",
            }
        )
        self.assertIsInstance(request, RetrieveAnswerTask)
        self.assertEqual(request.query, "Find the decision")

        with self.assertRaises(ValidationError):
            ExtractTask(
                task_type="extract",
                query="Find key details",
                fields=[{"name": "owner"}, {"name": " Owner "}],
            )

        with self.assertRaises(ValidationError):
            adapter.validate_python({"task_type": "unregistered", "query": "hello"})

    def test_markdown_rendering_is_a_deterministic_function(self):
        model = Mock()
        result = RetrieveAnswerResult(
            task_type="retrieve_answer",
            answer="The evidence supports the stated date.",
        )
        output = render_markdown(result, [])

        self.assertIn("The evidence supports the stated date.", output)
        model.ainvoke.assert_not_called()


class RegistryTests(unittest.IsolatedAsyncioTestCase):
    async def test_registered_retrieval_workflow_returns_typed_result(self):
        citation = {
            "id": "chunk-1",
            "doc_id": "doc-1",
            "doc_version": "v1",
            "source": "plans/initial.txt",
            "title": "initial",
            "document_type": "txt",
            "date": "",
            "section": "",
            "chunk_index": 0,
            "content": "The project ends in June.",
            "score": 0.9,
        }

        class FakeExecutor:
            async def ainvoke(self, _request):
                return {
                    "generation": "The project ends in June.",
                    "reranked_documents": [citation],
                }

        agent_system = SimpleNamespace(
            generator_llm=Mock(),
            critic_llm=Mock(),
        )
        registry = build_task_registry(agent_system, FakeExecutor())
        response = await registry.execute(
            RetrieveAnswerTask(
                task_type="retrieve_answer",
                query="When does the project end?",
                output_format="markdown",
            )
        )

        self.assertIsInstance(response, TaskResponse)
        self.assertEqual(response.status, "completed")
        self.assertEqual(response.result.answer, "The project ends in June.")
        self.assertEqual(response.sources[0].chunk_id, "chunk-1")
        self.assertIn("## Sources", response.rendered_output)
        agent_system.generator_llm.ainvoke.assert_not_called()
        agent_system.critic_llm.ainvoke.assert_not_called()
        self.assertEqual(
            [item.mode for item in registry.registrations()],
            [WorkflowMode.HYBRID, WorkflowMode.HYBRID, WorkflowMode.HYBRID],
        )
        self.assertEqual(
            registry.registrations()[0].steps[-1].mode,
            WorkflowMode.FUNCTION_ONLY,
        )
        self.assertNotIn(
            WorkflowMode.LLM_ONLY,
            [step.mode for step in registry.registrations()[0].steps[-1:]],
        )

    async def test_registry_rejects_unknown_task_type(self):
        registry = TaskWorkflowRegistry()
        request = RetrieveAnswerTask(task_type="retrieve_answer", query="Question")

        with self.assertRaises(TaskExecutionError):
            await registry.execute(request)

    async def test_extraction_validates_and_returns_requested_fields(self):
        class FakeExecutor:
            async def ainvoke(self, _request):
                return {
                    "generation": '{"values":{"owner":"Ada"}}',
                    "reranked_documents": [
                        {
                            "id": "owner-chunk",
                            "doc_id": "project-doc",
                            "doc_version": "v1",
                            "source": "project.txt",
                            "title": "Project",
                            "document_type": "txt",
                            "date": "",
                            "section": "",
                            "chunk_index": 0,
                            "content": "Ada owns the project.",
                            "score": 0.9,
                        }
                    ],
                }

        registry = build_task_registry(object(), FakeExecutor())
        response = await registry.execute(
            ExtractTask(
                task_type="extract",
                query="Who owns the project?",
                fields=[{"name": "owner"}],
            )
        )

        self.assertEqual(response.result.values, {"owner": "Ada"})

    async def test_comparison_uses_registered_model_and_critic(self):
        class FakeExecutor:
            async def ainvoke(self, request):
                source = request["source"]
                return {
                    "reranked_documents": [
                        {
                            "id": f"{source}-chunk",
                            "doc_id": source,
                            "doc_version": "v1",
                            "source": source,
                            "title": source,
                            "document_type": "txt",
                            "date": "",
                            "section": "",
                            "chunk_index": 0,
                            "content": f"Evidence in {source}.",
                            "score": 0.9,
                        }
                    ]
                }

        generator = SimpleNamespace(
            ainvoke=AsyncMock(
                return_value=SimpleNamespace(
                    content=(
                        '{"summary":"The date changed.",'
                        '"comparisons":[{"criterion":"date",'
                        '"values":{"old.txt":"June","new.txt":"July"},'
                        '"analysis":"The date moved from June to July."}]}'
                    )
                )
            )
        )
        critic = SimpleNamespace(
            ainvoke=AsyncMock(
                return_value=SimpleNamespace(
                    content=(
                        '{"groundedness":true,"relevance":true,'
                        '"insufficient_evidence":false,"unsupported_claims":[]}'
                    )
                )
            )
        )
        registry = build_task_registry(
            SimpleNamespace(generator_llm=generator, critic_llm=critic),
            FakeExecutor(),
        )
        response = await registry.execute(
            CompareTask(
                task_type="compare",
                sources=["old.txt", "new.txt"],
                criteria=["date"],
            )
        )

        self.assertEqual(response.result.comparisons[0].values["new.txt"], "July")
        self.assertEqual(len(response.sources), 2)
        generator.ainvoke.assert_awaited_once()
        critic.ainvoke.assert_awaited_once()


class TaskApiTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.previous_database_path = os.environ.get("TELEMETRY_DB_FILE")
        os.environ["TELEMETRY_DB_FILE"] = str(
            Path(self.temporary_directory.name) / "metrics.sqlite3"
        )
        initialize_metrics_store()

    def tearDown(self):
        if self.previous_database_path is None:
            os.environ.pop("TELEMETRY_DB_FILE", None)
        else:
            os.environ["TELEMETRY_DB_FILE"] = self.previous_database_path
        self.temporary_directory.cleanup()

    async def test_task_endpoint_validates_and_returns_registered_result(self):
        class FakeRegistry:
            async def execute(self, request):
                return TaskResponse(
                    task_id="task-1",
                    task_type=request.task_type,
                    status="completed",
                    output_format="json",
                    sources=[],
                    warnings=[],
                    artifact_refs=[],
                    result=RetrieveAnswerResult(
                        task_type="retrieve_answer",
                        answer="Supported response.",
                    ),
                )

        app.state.task_registry = FakeRegistry()
        app.state.request_timeout = 5
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/api/v1/tasks",
                json={
                    "task_type": "retrieve_answer",
                    "query": "What is supported?",
                },
            )
            invalid = await client.post(
                "/api/v1/tasks",
                json={"task_type": "unregistered", "query": "Do something"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["result"]["answer"], "Supported response.")
        self.assertRegex(response.headers["X-Request-ID"], r"^[a-f0-9]{32}$")
        self.assertEqual(invalid.status_code, 422)
        dashboard = read_dashboard_metrics()
        self.assertEqual(dashboard["summary"]["total_requests"], 2)


class ActiveNamespaceTests(unittest.TestCase):
    def test_promotes_only_after_expected_vector_count_is_visible(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ActiveNamespaceStore(Path(directory) / "active.json")
            store.promote("previous")

            promote_staged_namespace(FakeIndex(3), store, "staging", 3, 0)

            self.assertEqual(store.read("fallback"), "staging")

    def test_failed_validation_keeps_the_previous_namespace_active(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ActiveNamespaceStore(Path(directory) / "active.json")
            store.promote("previous")

            with self.assertRaises(TimeoutError):
                promote_staged_namespace(FakeIndex(2), store, "staging", 3, 0)

            self.assertEqual(store.read("fallback"), "previous")

    def test_invalid_active_manifest_fails_explicitly(self):
        with tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory) / "active.json"
            manifest.write_text("not-json", encoding="utf-8")
            store = ActiveNamespaceStore(manifest)

            with self.assertRaises(RuntimeError):
                store.read("fallback")


if __name__ == "__main__":
    unittest.main()
