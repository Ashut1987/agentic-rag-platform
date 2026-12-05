import json
import logging
import re
import uuid
from dataclasses import dataclass
from enum import Enum
from typing import Any, Awaitable, Callable, Optional

from pydantic import BaseModel, ValidationError

from ..domain.tasks import (
    CompareResult,
    CompareTask,
    ComparisonFinding,
    ExtractResult,
    ExtractTask,
    RetrieveAnswerResult,
    RetrieveAnswerTask,
    SourceCitation,
    TaskRequest,
    TaskResponse,
)
from ..retrieval.graph import parse_critic_verdict

logger = logging.getLogger(__name__)


class WorkflowMode(str, Enum):
    FUNCTION_ONLY = "function_only"
    LLM_ONLY = "llm_only"
    HYBRID = "hybrid"


class TaskExecutionError(RuntimeError):
    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


TaskHandler = Callable[[TaskRequest], Awaitable[TaskResponse]]


@dataclass(frozen=True)
class WorkflowStep:
    name: str
    mode: WorkflowMode


@dataclass(frozen=True)
class WorkflowRegistration:
    task_type: str
    mode: WorkflowMode
    handler: TaskHandler
    steps: tuple[WorkflowStep, ...]


class TaskWorkflowRegistry:
    def __init__(self) -> None:
        self._workflows: dict[str, WorkflowRegistration] = {}

    def register(
        self,
        task_type: str,
        mode: WorkflowMode,
        handler: TaskHandler,
        steps: tuple[WorkflowStep, ...],
    ) -> None:
        if task_type in self._workflows:
            raise ValueError(f"Workflow already registered: {task_type}")
        if not steps:
            raise ValueError("A workflow must declare at least one execution step.")
        self._workflows[task_type] = WorkflowRegistration(task_type, mode, handler, steps)

    async def execute(self, request: TaskRequest) -> TaskResponse:
        registration = self._workflows.get(request.task_type)
        if registration is None:
            raise TaskExecutionError("The requested task type is not registered.", 422)
        return await registration.handler(request)

    def registrations(self) -> tuple[WorkflowRegistration, ...]:
        return tuple(self._workflows.values())


class _ExtractionPayload(BaseModel):
    values: dict[str, Optional[str]]


class _ComparisonValue(BaseModel):
    criterion: str
    values: dict[str, Optional[str]]
    analysis: str


class _ComparisonPayload(BaseModel):
    summary: str
    comparisons: list[_ComparisonValue]


def _chunks(state: dict[str, Any]) -> list[dict[str, Any]]:
    return state.get("reranked_documents", [])


def _citations(chunks: list[dict[str, Any]]) -> list[SourceCitation]:
    citations = []
    seen = set()
    for chunk in chunks:
        chunk_id = chunk["id"]
        if chunk_id in seen:
            continue
        seen.add(chunk_id)
        citations.append(
            SourceCitation(
                chunk_id=chunk_id,
                document_id=chunk["doc_id"],
                document_version=chunk["doc_version"],
                source=chunk["source"],
                title=chunk["title"],
                document_type=chunk["document_type"],
                date=chunk["date"],
                section=chunk["section"],
                chunk_index=chunk["chunk_index"],
            )
        )
    return citations


def _response(
    request: TaskRequest,
    result: Any,
    sources: list[SourceCitation],
    warnings: Optional[list[str]] = None,
) -> TaskResponse:
    rendered_output = (
        render_markdown(result, sources) if request.output_format == "markdown" else None
    )
    return TaskResponse(
        task_id=str(uuid.uuid4()),
        task_type=request.task_type,
        status="completed",
        output_format=request.output_format,
        sources=sources,
        warnings=warnings or [],
        artifact_refs=[],
        result=result,
        rendered_output=rendered_output,
    )


def _parse_json_object(raw: str, output_name: str) -> dict[str, Any]:
    candidate = raw.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", candidate, re.DOTALL)
    if fenced:
        candidate = fenced.group(1)
    try:
        value = json.loads(candidate)
    except json.JSONDecodeError as error:
        logger.warning("%s output was not valid JSON.", output_name)
        raise TaskExecutionError(f"The model returned an invalid {output_name} result.") from error
    if not isinstance(value, dict):
        raise TaskExecutionError(f"The model returned an invalid {output_name} result.")
    return value


def _validate_payload(model: type[BaseModel], payload: dict[str, Any], name: str):
    try:
        return model.model_validate(payload)
    except ValidationError as error:
        logger.warning("%s output failed schema validation.", name)
        raise TaskExecutionError(f"The model returned an invalid {name} result.") from error


def render_markdown(result: Any, sources: list[SourceCitation]) -> str:
    if isinstance(result, RetrieveAnswerResult):
        sections = ["# Answer", result.answer]
    elif isinstance(result, ExtractResult):
        sections = ["# Extracted values"]
        sections.extend(
            f"- **{name}:** {value if value is not None else 'Not found'}"
            for name, value in result.values.items()
        )
    elif isinstance(result, CompareResult):
        sections = ["# Comparison", result.summary]
        sections.extend(f"- **{item.criterion}:** {item.analysis}" for item in result.comparisons)
    else:
        raise TypeError(f"Unsupported task result type: {type(result).__name__}")

    if sources:
        sections.extend(
            [
                "",
                "## Sources",
                *[
                    f"- {source.title} ({source.source}, chunk {source.chunk_index})"
                    for source in sources
                ],
            ]
        )
    return "\n\n".join(sections)


def build_task_registry(agent_system: Any, graph_executor: Any) -> TaskWorkflowRegistry:
    registry = TaskWorkflowRegistry()

    async def retrieve_answer(request: TaskRequest) -> TaskResponse:
        if not isinstance(request, RetrieveAnswerTask):
            raise TypeError("retrieve_answer workflow received an incompatible request")
        state = await graph_executor.ainvoke(
            {
                "query": request.query,
                "document_type": request.document_type,
                "source": request.source,
                "loop_count": 0,
            }
        )
        chunks = [] if state.get("rejected") else _chunks(state)
        return _response(
            request,
            RetrieveAnswerResult(
                task_type="retrieve_answer",
                answer=state["generation"],
            ),
            _citations(chunks),
        )

    async def extract(request: TaskRequest) -> TaskResponse:
        if not isinstance(request, ExtractTask):
            raise TypeError("extract workflow received an incompatible request")
        field_specs = [
            {"name": item.name, "description": item.description} for item in request.fields
        ]
        query = (
            "Extract the requested fields from the indexed documents. Return only "
            "one JSON object with a top-level 'values' object containing exactly "
            "the requested field names. Each value must be a string or null. Use "
            "null when the evidence does not provide a value; do not infer missing "
            f"facts. Fields: {json.dumps(field_specs)}. Context for: {request.query}"
        )
        state = await graph_executor.ainvoke(
            {
                "query": query,
                "document_type": request.document_type,
                "source": request.source,
                "loop_count": 0,
            }
        )
        chunks = [] if state.get("rejected") else _chunks(state)
        if state.get("rejected") or not chunks:
            values = {field.name: None for field in request.fields}
            warnings = ["Insufficient evidence to extract the requested fields."]
        else:
            payload = _validate_payload(
                _ExtractionPayload,
                _parse_json_object(state["generation"], "extraction"),
                "extraction",
            )
            expected = {field.name for field in request.fields}
            if set(payload.values) != expected:
                raise TaskExecutionError("The model returned an extraction with unexpected fields.")
            values = payload.values
            warnings = []
        return _response(
            request,
            ExtractResult(task_type="extract", values=values),
            _citations(chunks),
            warnings,
        )

    async def compare(request: TaskRequest) -> TaskResponse:
        if not isinstance(request, CompareTask):
            raise TypeError("compare workflow received an incompatible request")
        evidence_by_source: dict[str, list[dict[str, Any]]] = {}
        for source in request.sources:
            state = await graph_executor.ainvoke(
                {
                    "query": "Find evidence relevant to these comparison criteria: "
                    + "; ".join(request.criteria),
                    "source": source,
                    "loop_count": 0,
                }
            )
            evidence_by_source[source] = _chunks(state)
        if any(not chunks for chunks in evidence_by_source.values()):
            raise TaskExecutionError(
                "No indexed evidence was found for one or more comparison sources.",
                422,
            )

        context = "\n\n".join(
            f"Source: {source}\n"
            + "\n".join(
                f"[{chunk['source']}#{chunk['chunk_index']}] {chunk['content']}" for chunk in chunks
            )
            for source, chunks in evidence_by_source.items()
        )
        comparison_prompt = (
            "Compare the supplied source evidence using only what it states. Return "
            "only a JSON object with 'summary' and 'comparisons'. Each comparison "
            "must have 'criterion', 'values' (one string or null for each exact "
            "source key), and 'analysis'. Include every requested criterion exactly "
            "once. Do not invent facts.\n\n"
            f"Sources: {json.dumps(request.sources)}\n"
            f"Criteria: {json.dumps(request.criteria)}\n"
            f"Evidence:\n{context}"
        )
        model_response = await agent_system.generator_llm.ainvoke(comparison_prompt)
        payload = _validate_payload(
            _ComparisonPayload,
            _parse_json_object(str(model_response.content), "comparison"),
            "comparison",
        )
        if [item.criterion for item in payload.comparisons] != request.criteria:
            raise TaskExecutionError(
                "The model returned a comparison with missing or unexpected criteria."
            )
        if any(set(item.values) != set(request.sources) for item in payload.comparisons):
            raise TaskExecutionError("The model returned a comparison with unexpected source keys.")

        critic_prompt = (
            "Evaluate whether every factual claim in this JSON comparison is "
            "supported by the supplied evidence and addresses the requested criteria. "
            "Return only JSON with boolean fields groundedness, relevance, "
            "insufficient_evidence, and unsupported_claims as an array of strings.\n\n"
            f"Criteria: {json.dumps(request.criteria)}\n"
            f"Evidence:\n{context}\n\nComparison:\n{json.dumps(payload.model_dump())}"
        )
        critic_response = await agent_system.critic_llm.ainvoke(critic_prompt)
        verdict = parse_critic_verdict(str(critic_response.content))
        if (
            not verdict["groundedness"]
            or not verdict["relevance"]
            or verdict["insufficient_evidence"]
        ):
            raise TaskExecutionError("The comparison did not pass the evidence quality check.")

        all_chunks = [chunk for chunks in evidence_by_source.values() for chunk in chunks]
        result = CompareResult(
            task_type="compare",
            summary=payload.summary,
            comparisons=[ComparisonFinding(**item.model_dump()) for item in payload.comparisons],
        )
        return _response(request, result, _citations(all_chunks))

    registry.register(
        "retrieve_answer",
        WorkflowMode.HYBRID,
        retrieve_answer,
        (
            WorkflowStep("validate_request", WorkflowMode.FUNCTION_ONLY),
            WorkflowStep("retrieve_and_rerank", WorkflowMode.HYBRID),
            WorkflowStep("generate_answer", WorkflowMode.LLM_ONLY),
            WorkflowStep("critic_review", WorkflowMode.LLM_ONLY),
            WorkflowStep("render_output", WorkflowMode.FUNCTION_ONLY),
        ),
    )
    registry.register(
        "extract",
        WorkflowMode.HYBRID,
        extract,
        (
            WorkflowStep("validate_request", WorkflowMode.FUNCTION_ONLY),
            WorkflowStep("retrieve_and_extract", WorkflowMode.HYBRID),
            WorkflowStep("validate_extraction_schema", WorkflowMode.FUNCTION_ONLY),
            WorkflowStep("render_output", WorkflowMode.FUNCTION_ONLY),
        ),
    )
    registry.register(
        "compare",
        WorkflowMode.HYBRID,
        compare,
        (
            WorkflowStep("validate_request", WorkflowMode.FUNCTION_ONLY),
            WorkflowStep("retrieve_sources", WorkflowMode.HYBRID),
            WorkflowStep("generate_comparison", WorkflowMode.LLM_ONLY),
            WorkflowStep("critic_review", WorkflowMode.LLM_ONLY),
            WorkflowStep("render_output", WorkflowMode.FUNCTION_ONLY),
        ),
    )
    return registry
