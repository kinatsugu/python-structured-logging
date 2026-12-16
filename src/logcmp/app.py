"""3つのバックエンドを組み込める小さな FastAPI アプリ。

起動例: LOG_BACKEND=structlog uv run python -m logcmp.app
LOG_FORMAT=console にすると開発向けの見やすい表示になる。

uvicorn を log_config=None で起動するのは、uvicorn が自分のロガーに専用のハンドラーを付けて
ルートロガーへ流さない設定をするのを止め、uvicorn のログも同じ JSON にするため。
"""

import os
import sys
import time
import uuid
from collections.abc import Awaitable, Callable
from types import ModuleType

import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response

from logcmp.backends import BACKENDS


def create_app(backend: ModuleType) -> FastAPI:
    app = FastAPI()

    @app.middleware("http")
    async def access_log(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex
        with backend.bound(request_id=request_id):
            started = time.perf_counter()
            try:
                response = await call_next(request)
            except Exception:
                backend.exception("request_failed", path=request.url.path)
                raise
            backend.info(
                "request_finished",
                method=request.method,
                path=request.url.path,
                status=response.status_code,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
            )
        response.headers["x-request-id"] = request_id
        return response

    @app.get("/orders/{order_id}")
    async def get_order(order_id: int) -> dict[str, int]:
        if order_id <= 0:
            backend.info("order_not_found", order_id=order_id)
            raise HTTPException(status_code=404)
        backend.info("order_loaded", order_id=order_id)
        return {"order_id": order_id}

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("unexpected")

    return app


def _from_env() -> FastAPI:
    backend = BACKENDS[os.environ.get("LOG_BACKEND", "structlog")]
    backend.configure(sys.stdout, json_output=os.environ.get("LOG_FORMAT", "json") == "json")
    return create_app(backend)


if __name__ == "__main__":
    uvicorn.run(_from_env(), log_config=None, access_log=False)
