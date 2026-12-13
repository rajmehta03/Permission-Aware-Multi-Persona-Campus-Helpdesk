"""
HTTP client for the FastAPI backend. The UI never imports backend code: every login,
chat turn, history operation and dashboard figure goes through the API, so server-side
authentication and policy checks always apply.
"""
import os
from typing import Any, Dict, Optional, Tuple

import requests

API_BASE_URL = os.getenv("API_BASE_URL", "http://127.0.0.1:8000")


def call(method: str, path: str, token: Optional[str] = None, timeout: float = 15.0,
         **kwargs) -> Tuple[int, Optional[Dict[str, Any]]]:
    """Returns (status_code, json body or None). Status 0 means the backend is unreachable."""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        resp = requests.request(method, f"{API_BASE_URL}{path}", headers=headers, timeout=timeout, **kwargs)
    except requests.RequestException:
        return 0, {"message": "The campus assistant service is not reachable. Please try again shortly."}
    try:
        return resp.status_code, resp.json()
    except ValueError:
        return resp.status_code, None


def message(body: Optional[Dict[str, Any]], default: str = "Request failed") -> str:
    return (body or {}).get("message") or default
