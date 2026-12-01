import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes import router
from app.bootstrap import init_database
from app.config import get_settings
from app.database import check_connection
from app.logging_config import setup_logging
from app.scheduler import shutdown_scheduler, start_scheduler

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    setup_logging(settings.log_level)
    init_database()
    if settings.scheduler_enabled:
        start_scheduler()
    yield
    shutdown_scheduler()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Мониторинг цен конкурентов",
        summary="Приём данных парсеров, история цен и сопоставление товаров",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(router)

    @app.get("/health", tags=["service"])
    def health() -> dict:
        try:
            check_connection()
        except Exception as exc:
            logger.exception("база недоступна")
            raise HTTPException(status_code=503, detail="база данных недоступна") from exc
        return {"status": "ok", "database": "ok"}

    @app.get("/", include_in_schema=False)
    def root() -> dict:
        return {"service": "price-monitor", "docs": "/docs"}

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        logger.error("ошибка тела запроса %s %s: %s", request.method, request.url.path, exc.errors())
        return JSONResponse(status_code=422, content=jsonable_encoder({"detail": exc.errors()}))

    return app


app = create_app()
