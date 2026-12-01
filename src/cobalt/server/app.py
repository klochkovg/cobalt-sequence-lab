"""The FastAPI application of the cobalt server: endpoints, routers and middleware setup."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import (
    APIRouter,
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from cobalt import __version__
from cobalt.core.analysis.folding import DEFAULT_ADAPTER
from cobalt.core.analysis.normalize import OutputFormat
from cobalt.core.model.inspect import InspectReport
from cobalt.core.model.qc import QCReport
from cobalt.core.model.stats import SortKey, StatsRow
from cobalt.core.pipeline.run import PipelineRun, RunSummary
from cobalt.server.auth import AuthDependency
from cobalt.server.config import DEFAULT_API_PREFIX, DEFAULT_MAX_UPLOAD_MB, normalize_api_prefix
from cobalt.server.middleware import (
    BYTES_PER_MB,
    BodySizeLimitMiddleware,
    InternalErrorMiddleware,
    UIStaticFiles,
)
from cobalt.server.pipelines import (
    PipelineExistsError,
    PipelineRecord,
    PipelineStore,
    PipelineStoreError,
)
from cobalt.server.registry import RunRegistry
from cobalt.server.uploads import (
    InspectOptions,
    inspect_upload,
    normalize_upload,
    stats_rows,
    validate_upload,
)
from cobalt.server.users import User, UserStore

log = logging.getLogger(__name__)

API_TITLE = "Cobalt Sequence Lab"
# A compressed upload may expand to this many times the upload limit
DECOMPRESSED_LIMIT_FACTOR = 10

# Response headers of /normalize that browsers may read across origins
NORMALIZE_HEADERS = [
    "Content-Disposition",
    "X-Records-Read",
    "X-Records-Written",
    "X-Records-Skipped",
]


class RoleOut(BaseModel):
    """A role, as part of the `GET /me` answer."""

    id: int
    name: str


class Me(BaseModel):
    """The current user with its role, as `GET /me` returns it."""

    id: int
    name: str
    email: str | None
    description: str
    role_id: int
    role: RoleOut

    @classmethod
    def from_user(cls, user: User) -> Me:
        return cls(
            id=user.id,
            name=user.name,
            email=user.email,
            description=user.description,
            role_id=user.role.id,
            role=RoleOut(id=user.role.id, name=user.role.name),
        )


class PipelineSummary(BaseModel):
    """A registered pipeline, as `GET /pipelines` lists it."""

    name: str
    version: str
    description: str
    created_at: datetime
    created_by: str | None

    @classmethod
    def from_record(cls, record: PipelineRecord) -> PipelineSummary:
        return cls(
            name=record.name,
            version=record.version,
            description=record.description,
            created_at=record.created_at,
            created_by=record.created_by,
        )


class PipelineDetail(PipelineSummary):
    """A registered pipeline with its definition, as `GET /pipelines/{name}/{version}` returns it."""

    definition: str


class PipelineRequest(BaseModel):
    """Request body to register a pipeline; `pipeline` is the YAML definition text."""

    pipeline: str


class FoldRequest(BaseModel):
    """Request body for RNA folding of a manual sequence input."""

    sequence: str
    adapter: str = DEFAULT_ADAPTER


class RunRequest(BaseModel):
    """Request body for a pipeline run; `pipeline` is the YAML definition text."""

    pipeline: str
    params: dict[str, str] = {}
    backend: str = "local"
    resume: bool = False


def _not_implemented(command: str) -> HTTPException:
    """Build the error that stub endpoints raise, worded like the CLI stubs."""
    return HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail=f"cobalt {command} is not implemented yet",
    )


def get_runs(request: Request) -> RunRegistry:
    """FastAPI dependency: the run registry of the app serving `request`."""
    registry: RunRegistry = request.app.state.runs
    return registry


def get_pipelines(request: Request) -> PipelineStore:
    """FastAPI dependency: the pipeline store of the app serving `request`."""
    pipelines: PipelineStore = request.app.state.pipelines
    return pipelines


def get_users(request: Request) -> UserStore:
    """FastAPI dependency: the user store of the app serving `request`."""
    users: UserStore = request.app.state.users
    return users


async def _no_auth() -> User | None:
    """Auth dependency without authentication: every caller is the default user."""
    return None


def build_app(
    cors_origins: Sequence[str] | None = None,
    auth: AuthDependency | None = None,
    api_prefix: str = DEFAULT_API_PREFIX,
    max_upload_mb: int = DEFAULT_MAX_UPLOAD_MB,
    ui_dist: Path | None = None,
    runs: RunRegistry | None = None,
    users: UserStore | None = None,
    pipelines: PipelineStore | None = None,
) -> FastAPI:
    """Build the FastAPI application.

    Every endpoint, the OpenAPI schema and the docs are served under `api_prefix` ("" for none).
    CORS is disabled when `cors_origins` is None; an empty sequence allows any origin.
    `auth` guards the processing endpoints; the version (`<prefix>/`) and `<prefix>/health`
    stay public. Request bodies over `max_upload_mb` MiB (0: no limit) give 413. `ui_dist`
    serves the built UI at `/`; it needs a non-empty `api_prefix`.
    `runs` is the run registry the app keeps for its lifetime (`app.state.runs`); by default a
    new in-memory one. `/runs` and `/runs/{run_id}` answer from it; `/foldrna` and `/run` are
    stubs that answer 501 Not Implemented for now.
    `users` is the user store (`app.state.users`); by default a new in-memory one. `/me` answers
    the record and role of the user that `auth` authenticated, or the store's default user for a caller without an
    account (any caller when `auth` is None).
    `pipelines` is the pipeline store (`app.state.pipelines`); by default an in-memory one on the
    user store's database. `/pipelines` lists, shows and registers pipelines.
    """
    prefix = normalize_api_prefix(api_prefix)
    if ui_dist is not None and not prefix:
        raise ValueError("serving the UI needs an API prefix")
    max_bytes = max_upload_mb * BYTES_PER_MB or None
    max_decompressed = max_bytes * DECOMPRESSED_LIMIT_FACTOR if max_bytes else None

    app = FastAPI(
        title=API_TITLE,
        version=__version__,
        openapi_url=f"{prefix}/openapi.json",
        docs_url=f"{prefix}/docs",
        redoc_url=None,
    )
    # The one run registry of this app, handed to endpoints by get_runs
    app.state.runs = runs if runs is not None else RunRegistry()
    app.state.users = users if users is not None else UserStore()
    app.state.pipelines = pipelines if pipelines is not None else PipelineStore(app.state.users.db)
    # FastAPI runs a dependency once per request: /me reuses the router's auth result
    caller_dependency = auth or _no_auth
    public = APIRouter()
    api = APIRouter(dependencies=[Depends(auth)] if auth else [])

    # Middleware added last runs first: CORS, then JSON 500s, then the size limit
    if max_bytes:
        app.add_middleware(BodySizeLimitMiddleware, max_bytes=max_bytes)
    app.add_middleware(InternalErrorMiddleware)
    if cors_origins is not None:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(cors_origins) or ["*"],
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=NORMALIZE_HEADERS,
        )

    async def root() -> dict[str, Any]:
        return {"title": API_TITLE, "version": __version__}

    # The version answers both with and without the trailing slash
    public.add_api_route("/", root, methods=["GET"])
    if prefix:
        app.add_api_route(prefix, root, methods=["GET"], include_in_schema=False)

    @public.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @api.get("/me", response_model=Me)
    def me(
        store: Annotated[UserStore, Depends(get_users)],
        # A default, not Annotated: string annotations can't see the local caller_dependency
        caller: User | None = Depends(caller_dependency),  # noqa: B008
    ) -> Me:
        user = caller if caller is not None else store.default_user()
        return Me.from_user(user)

    @api.post("/stats", response_model=list[StatsRow])
    def stats(
        file: Annotated[list[UploadFile] | None, File()] = None,
        sequence: Annotated[str | None, Form()] = None,
        sort: Annotated[SortKey | None, Form()] = None,
        desc: Annotated[bool, Form()] = False,
    ) -> list[StatsRow]:
        # Sync handler: FastAPI runs it in a thread pool, so file I/O doesn't block the loop
        return stats_rows(file, sequence, sort, desc, max_decompressed)

    @api.post("/inspect", response_model=InspectReport)
    def inspect(
        file: UploadFile,
        overview_only: Annotated[bool, Form()] = False,
        output_seq_number: Annotated[int | None, Form(ge=0)] = None,
        offset: Annotated[int, Form(ge=0)] = 0,
        include_sequence: Annotated[bool, Form()] = True,
        max_warnings: Annotated[int | None, Form(ge=0)] = None,
    ) -> InspectReport:
        # Sync handler: FastAPI runs it in a thread pool, so file I/O doesn't block the loop
        options = InspectOptions(
            overview_only, output_seq_number, offset, include_sequence, max_warnings
        )
        return inspect_upload(file, options, max_decompressed)

    @api.post("/validate", response_model=QCReport)
    def validate(
        file: UploadFile,
        max_warnings: Annotated[int | None, Form(ge=0)] = None,
    ) -> QCReport:
        return validate_upload(file, max_warnings, max_decompressed)

    @api.post("/normalize", response_class=PlainTextResponse)
    def normalize(
        file: UploadFile,
        fmt: Annotated[OutputFormat, Form(alias="format")] = "fasta",
    ) -> PlainTextResponse:
        result = normalize_upload(file, fmt, max_decompressed)
        return PlainTextResponse(result.text, headers=result.headers())

    @api.post("/foldrna")
    async def foldrna(body: FoldRequest):
        raise _not_implemented("foldrna")

    @api.post("/run")
    async def run(body: RunRequest):
        raise _not_implemented("run")

    @api.get("/runs", response_model=list[RunSummary])
    def runs_list(registry: Annotated[RunRegistry, Depends(get_runs)]) -> list[RunSummary]:
        return [RunSummary.from_run(run) for run in registry.list_runs()]

    @api.get("/runs/{run_id}", response_model=PipelineRun)
    def runs_show(run_id: str, registry: Annotated[RunRegistry, Depends(get_runs)]) -> PipelineRun:
        run = registry.get(run_id)
        if run is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"run not found: {run_id}")
        return run

    @api.get("/pipelines", response_model=list[PipelineSummary])
    def pipelines_list(
        store: Annotated[PipelineStore, Depends(get_pipelines)],
    ) -> list[PipelineSummary]:
        return [PipelineSummary.from_record(record) for record in store.list_pipelines()]

    @api.get("/pipelines/{name}/{version}", response_model=PipelineDetail)
    def pipelines_show(
        name: str, version: str, store: Annotated[PipelineStore, Depends(get_pipelines)]
    ) -> PipelineDetail:
        record = store.get(name, version)
        if record is None:
            raise HTTPException(
                status.HTTP_404_NOT_FOUND, detail=f"pipeline not found: {name} {version}"
            )
        # A missing or changed definition file is a server fault: a JSON 500 via the middleware
        definition = store.definition(record)
        summary = PipelineSummary.from_record(record)
        return PipelineDetail(**summary.model_dump(), definition=definition)

    @api.post("/pipelines", response_model=PipelineSummary, status_code=status.HTTP_201_CREATED)
    def pipelines_add(
        body: PipelineRequest,
        store: Annotated[PipelineStore, Depends(get_pipelines)],
        caller: User | None = Depends(caller_dependency),  # noqa: B008
    ) -> PipelineSummary:
        try:
            record = store.add(body.pipeline, created_by=caller)
        except PipelineExistsError as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, detail=str(exc)) from None
        except PipelineStoreError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None
        return PipelineSummary.from_record(record)

    app.include_router(public, prefix=prefix)
    app.include_router(api, prefix=prefix)
    if ui_dist is not None:
        # Mounted last: the API routes match first
        app.mount("/", UIStaticFiles(ui_dist, prefix), name="ui")
    return app
