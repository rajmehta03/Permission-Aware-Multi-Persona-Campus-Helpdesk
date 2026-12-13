"""
Main FastAPI Application Entrypoint
Permission-Aware Multi-Persona Campus Helpdesk Backend
"""
import os
import uuid
import time
from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend.core.config import settings
from backend.core.logging import logger
from backend.api.health import router as health_router
from backend.api.auth import router as auth_router
from backend.api.chat import router as chat_router, audit_router
from backend.api.graph_data import router as data_router
from backend.api.vector import router as vector_router
from backend.api.conversations import router as conversations_router
from backend.api.governance import router as governance_router, ERROR_COUNTER
from backend.api.responses import APIResponse


def create_application() -> FastAPI:
    """Application factory for the FastAPI backend."""
    app = FastAPI(
        title=settings.APP_NAME,
        description="Local-First Responsible AI Campus Helpdesk with Hybrid GraphRAG & Permission Control",
        version="1.0.0",
        docs_url="/api/docs" if settings.DEBUG else None,
        redoc_url="/api/redoc" if settings.DEBUG else None,
    )

    # CORS configuration for Streamlit frontend
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
    )

    # Oversized request bodies are rejected before any parsing (DoS / abuse guard)
    @app.middleware("http")
    async def request_size_guard(request: Request, call_next):
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > settings.MAX_REQUEST_BYTES:
            return JSONResponse(status_code=413, content=APIResponse(
                success=False, status_code=413, message="Request body too large").model_dump(mode="json"))
        return await call_next(request)

    # Request ID and Latency Middleware
    @app.middleware("http")
    async def request_context_middleware(request: Request, call_next):
        request_id = request.headers.get("X-Request-ID", str(uuid.uuid4()))
        request.state.request_id = request_id
        start_time = time.time()

        logger.info(f"[{request_id}] START {request.method} {request.url.path}")
        try:
            response = await call_next(request)
            if response.status_code >= 500:
                ERROR_COUNTER[response.status_code] += 1
            process_time = (time.time() - start_time) * 1000
            response.headers["X-Request-ID"] = request_id
            response.headers["X-Process-Time-MS"] = f"{process_time:.2f}"
            logger.info(f"[{request_id}] END {response.status_code} in {process_time:.2f}ms")
            return response
        except Exception as exc:
            process_time = (time.time() - start_time) * 1000
            ERROR_COUNTER[500] += 1
            logger.error(f"[{request_id}] UNHANDLED ERROR in {process_time:.2f}ms: {exc}", exc_info=True)
            return JSONResponse(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                content=APIResponse(
                    success=False,
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    message="Internal Server Error: An unexpected failure occurred.",
                    # Never echo exception text to clients; details stay in the server log.
                    error="Internal server error",
                    request_id=request_id
                ).model_dump(mode="json")
            )

    # Global Exception Handlers
    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException):
        request_id = getattr(request.state, "request_id", None)
        return JSONResponse(
            status_code=exc.status_code,
            content=APIResponse(
                success=False,
                status_code=exc.status_code,
                message=exc.detail,
                request_id=request_id
            ).model_dump(mode="json")
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exc: RequestValidationError):
        request_id = getattr(request.state, "request_id", None)
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content=APIResponse(
                success=False,
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                message="Request payload validation failed",
                error=str(exc.errors()),
                request_id=request_id
            ).model_dump(mode="json")
        )

    @app.on_event("startup")
    def _ensure_tables():
        """Creates any missing tables (never alters or drops existing ones)."""
        from backend.database.connection import Base, engine
        import backend.database.models  # noqa: F401  (register models)
        Base.metadata.create_all(bind=engine)
        from backend.database.migrations import run_pending
        run_pending(engine)  # versioned column changes to existing tables

    @app.on_event("startup")
    def _warm_models():
        """Loads the embedding model, the re-ranker and qwen2.5:3b in the background, so the first
        user question does not pay a 15-25 s cold start (measured 2026-11-20). Failures are logged
        only: requests still work, they are just slower."""
        import threading

        def warm():
            try:
                from backend.retrieval.vector_retriever import CampusVectorRetriever
                CampusVectorRetriever.search("minimum attendance requirement", "Visitor", top_k=1)
                from backend.agents.response_generator import ResponseGenerator
                ResponseGenerator._call_ollama("Reply with OK.", max_tokens=2)
                logger.info("Model warm-up finished.")
            except Exception as e:  # pragma: no cover - best effort
                logger.warning(f"Model warm-up skipped: {type(e).__name__}")
        if os.getenv("SKIP_MODEL_WARMUP") != "1":
            threading.Thread(target=warm, name="model-warmup", daemon=True).start()

    # Include Routers
    app.include_router(health_router, prefix="/api")
    app.include_router(auth_router, prefix="/api")
    app.include_router(chat_router)
    app.include_router(conversations_router)
    app.include_router(audit_router)
    app.include_router(data_router)
    app.include_router(vector_router)
    app.include_router(governance_router)

    # Root Endpoint
    @app.get("/", response_model=APIResponse[dict])
    async def root():
        return APIResponse(
            success=True,
            status_code=status.HTTP_200_OK,
            message=f"{settings.APP_NAME} API Operational",
            data={
                "version": "1.0.0",
                "institution": "SRM Institute of Science and Technology",
                "department": "Computer Science & Engineering",
                "docs_url": "/api/docs" if settings.DEBUG else "disabled"
            }
        )

    return app


app = create_application()

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("backend.main:app", host=settings.API_HOST, port=settings.API_PORT, reload=settings.DEBUG)
