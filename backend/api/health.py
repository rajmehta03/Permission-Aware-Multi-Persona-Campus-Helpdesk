"""
System Health & Diagnostic Endpoints
Checks database connectivity, Ollama daemon, and service health.
"""
from fastapi import APIRouter, status
import httpx
from backend.core.config import settings
from backend.database.connection import check_db_health, check_neo4j_health, _is_port_open
from backend.api.responses import APIResponse

router = APIRouter(prefix="/health", tags=["Health & Diagnostics"])


async def check_ollama_health() -> dict:
    """Checks local Ollama service connectivity without blocking."""
    # Fast non-blocking socket check first
    if not _is_port_open("127.0.0.1", 11434, timeout=0.5):
        return {
            "status": "offline",
            "connected": False,
            "error": "Ollama service not running on http://127.0.0.1:11434"
        }

    try:
        # 10 s: while qwen2.5:3b is being loaded on CPU, Ollama can take ~4 s to list models
        # (a 1 s limit reported a working Ollama as "unhealthy", 2026-11-21).
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(f"{settings.OLLAMA_BASE_URL}/api/tags")
            if resp.status_code == 200:
                models = [m.get("name") for m in resp.json().get("models", [])]
                return {
                    "status": "healthy",
                    "connected": True,
                    "available_models": models
                }
            return {
                "status": "degraded",
                "connected": True,
                "error": f"Unexpected status {resp.status_code}"
            }
    except Exception as e:
        return {
            "status": "unhealthy",
            "connected": False,
            "error": str(e)
        }


@router.get("", response_model=APIResponse[dict])
async def full_health_check():
    """Returns comprehensive system health status across all infrastructure tiers."""
    db_health = check_db_health()
    neo4j_health = check_neo4j_health()
    ollama_health = await check_ollama_health()

    overall_healthy = db_health.get("connected", False)

    data = {
        "service": settings.APP_NAME,
        "environment": settings.APP_ENV,
        "relational_db": db_health,
        "graph_db": neo4j_health,
        "local_llm_runtime": ollama_health,
        "vector_store": {"type": settings.VECTOR_STORE_TYPE, "status": "ready"}
    }

    return APIResponse(
        success=overall_healthy,
        status_code=status.HTTP_200_OK if overall_healthy else status.HTTP_503_SERVICE_UNAVAILABLE,
        message="System health diagnosis complete",
        data=data
    )


@router.get("/live", response_model=APIResponse[dict])
async def liveness_probe():
    """Simple liveness probe indicating HTTP service is running."""
    return APIResponse(
        success=True,
        status_code=status.HTTP_200_OK,
        message="Service is alive",
        data={"alive": True}
    )
