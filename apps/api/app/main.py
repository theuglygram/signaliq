import logging
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.analysis.router import router as analysis_router
from app.config import Settings, get_settings
from app.errors import AppError
from app.logging_setup import request_id_var, setup_logging
from app.market.router import router as markets_router
from app.market.service import MarketDataService
from app.odds.router import router as odds_router
from app.signals.router import router as signals_router

logger = logging.getLogger("signaliq.api")

REQUEST_ID_HEADER = "x-request-id"

_HTTP_CODES = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    422: "validation_error",
    429: "rate_limited",
}


def _error_response(
    status_code: int,
    code: str,
    message: str,
    request: Request,
    details: object | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    request_id = getattr(request.state, "request_id", None) or request_id_var.get()
    error: dict[str, object] = {"code": code, "message": message, "request_id": request_id}
    if details is not None:
        error["details"] = details
    response = JSONResponse(status_code=status_code, content={"error": error}, headers=headers)
    if request_id:
        response.headers[REQUEST_ID_HEADER] = request_id
    return response


def _register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException):
        code = _HTTP_CODES.get(exc.status_code, "http_error")
        message = exc.detail if isinstance(exc.detail, str) else "HTTP error"
        details = None if isinstance(exc.detail, str) else exc.detail
        return _error_response(
            exc.status_code, code, message, request, details, getattr(exc, "headers", None)
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exc: RequestValidationError):
        details = [
            {"loc": list(err.get("loc", [])), "msg": err.get("msg"), "type": err.get("type")}
            for err in exc.errors()
        ]
        return _error_response(422, "validation_error", "Request validation failed", request, details)

    @app.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError):
        if exc.status_code >= 500:
            logger.warning(
                "app error", extra={"code": exc.code, "path": request.url.path, "error": exc.message}
            )
        return _error_response(
            exc.status_code, exc.code, exc.message, request, exc.details, exc.headers
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception):
        logger.exception("Unhandled error", extra={"path": request.url.path})
        return _error_response(500, "internal_error", "Internal server error", request)


def create_app(
    settings: Settings | None = None, market_service: MarketDataService | None = None
) -> FastAPI:
    settings = settings or get_settings()
    setup_logging(settings.log_level)

    app = FastAPI(title=settings.app_name, version=settings.version)
    app.state.settings = settings
    # None = built lazily on first /markets request (see app.market.router).
    app.state.market_service = market_service

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next):
        request_id = request.headers.get(REQUEST_ID_HEADER) or uuid.uuid4().hex
        request.state.request_id = request_id
        token = request_id_var.set(request_id)
        start = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            response.headers[REQUEST_ID_HEADER] = request_id
            return response
        finally:
            logger.info(
                "request",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": status_code,
                    "duration_ms": round((time.perf_counter() - start) * 1000, 2),
                },
            )
            request_id_var.reset(token)

    # Added after the request-id middleware so CORS is the outermost layer.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[REQUEST_ID_HEADER],
    )

    _register_exception_handlers(app)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/version")
    async def version() -> dict[str, str]:
        return {"name": settings.app_name, "version": settings.version}

    app.include_router(signals_router)
    app.include_router(markets_router)
    app.include_router(analysis_router)
    app.include_router(odds_router)

    return app


app = create_app()
