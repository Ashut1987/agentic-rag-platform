import asyncio
import logging
import os
from contextlib import asynccontextmanager
from typing import List, Literal, Optional

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, field_validator

from .application.workflows import TaskExecutionError, build_task_registry
from .domain.tasks import (
    SourceCitation,
    TaskRequest,
    TaskResponse,
)
from .retrieval.graph import ProductionAgentGraph

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(application: FastAPI):
    graph = ProductionAgentGraph()
    application.state.agent_executor = graph.build_graph()
    application.state.agent_system = graph
    application.state.task_registry = build_task_registry(graph, application.state.agent_executor)
    application.state.request_timeout = float(os.getenv("REQUEST_TIMEOUT_SECONDS", "120"))
    yield


app = FastAPI(
    title="Agentic RAG Core Gateway API",
    description="API for the local Agentic RAG document assistant.",
    version="1.2.0",
    lifespan=lifespan,
)

allowed_origins = [
    origin.strip()
    for origin in os.getenv("CORS_ORIGINS", "http://localhost:8501,http://127.0.0.1:8501").split(
        ","
    )
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


class QueryRequest(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    document_type: Optional[Literal["txt", "pdf", "docx"]] = None
    source: Optional[str] = Field(default=None, max_length=512)

    @field_validator("query")
    @classmethod
    def reject_blank_query(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Query text cannot be blank.")
        return normalized

    @field_validator("source")
    @classmethod
    def normalize_source(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("Source filter cannot be blank.")
        return normalized


class QueryResponse(BaseModel):
    query: str
    generation: str
    sub_queries: List[str]
    retrieved_documents: List[str]
    sources: List[SourceCitation]


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/ready")
async def readiness(request: Request):
    dependencies = await request.app.state.agent_system.check_dependencies()
    is_ready = all(dependencies.values())
    if not is_ready:
        raise HTTPException(
            status_code=503,
            detail={"status": "not_ready", "dependencies": dependencies},
        )
    return {"status": "ready", "dependencies": dependencies}


@app.post("/api/v1/query", response_model=QueryResponse)
async def query_agent_endpoint(request: QueryRequest, http_request: Request):
    try:
        final_state = await asyncio.wait_for(
            http_request.app.state.agent_executor.ainvoke(
                {
                    "query": request.query,
                    "document_type": request.document_type,
                    "source": request.source,
                    "loop_count": 0,
                }
            ),
            timeout=http_request.app.state.request_timeout,
        )
    except asyncio.TimeoutError:
        raise HTTPException(
            status_code=504, detail="The request exceeded the processing time limit."
        )
    except Exception as error:
        logger.error("Agent request failed (%s).", type(error).__name__)
        raise HTTPException(status_code=500, detail="The request could not be processed.")

    chunks = [] if final_state.get("rejected") else final_state.get("reranked_documents", [])
    sources = []
    seen_sources = set()
    for chunk in chunks:
        source_id = chunk["id"]
        if source_id in seen_sources:
            continue
        seen_sources.add(source_id)
        sources.append(
            SourceCitation(
                chunk_id=chunk["id"],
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

    return QueryResponse(
        query=final_state["query"],
        generation=final_state["generation"],
        sub_queries=final_state.get("sub_queries", []),
        retrieved_documents=[chunk["content"] for chunk in chunks],
        sources=sources,
    )


@app.post("/api/v1/tasks", response_model=TaskResponse)
async def execute_task_endpoint(request: TaskRequest, http_request: Request):
    try:
        return await asyncio.wait_for(
            http_request.app.state.task_registry.execute(request),
            timeout=http_request.app.state.request_timeout,
        )
    except asyncio.TimeoutError:
        raise HTTPException(status_code=504, detail="The task exceeded the processing time limit.")
    except TaskExecutionError as error:
        logger.info("Task was not completed (%s).", type(error).__name__)
        raise HTTPException(status_code=error.status_code, detail=str(error))
    except Exception as error:
        logger.error("Task execution failed (%s).", type(error).__name__)
        raise HTTPException(status_code=500, detail="The task could not be completed.")


def main() -> None:
    uvicorn.run(
        "agentic_rag_platform.api:app",
        host=os.getenv("API_HOST", "127.0.0.1"),
        port=int(os.getenv("API_PORT", "8000")),
        reload=False,
    )


if __name__ == "__main__":
    main()
