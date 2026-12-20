import asyncio
import contextlib
import importlib.util
import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import FastAPI

from app import __version__
from app.api.health import router as health_router
from app.api.v1.audit import router as audit_router
from app.api.v1.grants import router as grants_router
from app.api.v1.identity import router as identity_router
from app.api.v1.license import router as license_router
from app.api.v1.local_login import router as local_login_router
from app.api.v1.memberships import router as memberships_router
from app.api.v1.tools import router as tools_router
from app.api.v1.upstreams import router as upstreams_router
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.database.session import create_database_resources
from app.middleware.request_context import RequestContextMiddleware

logger = logging.getLogger("asg.application")

_DEFAULT_PORTS = {"https": "443", "http": "80"}


def expand_default_ports(hosts: list[str], origins: list[str]) -> tuple[list[str], list[str]]:
    """Treat an authority with and without its default port as the same one.

    HTTPS clients send ``Host: gateway.example.com``, not ``...:443``, and
    browsers omit default ports from ``Origin``. The MCP SDK compares exactly,
    so ``gateway.example.com:443`` alone would reject every real request. The
    hostname check (DNS-rebinding protection) is unchanged.
    """
    expanded_hosts: list[str] = []
    for host in hosts:
        candidates = [host]
        name, _, port = host.rpartition(":")
        if port in _DEFAULT_PORTS.values() and name:
            candidates.append(name)
        elif not host.endswith(":*") and not (port.isdigit() and name):
            candidates += [f"{host}:{default}" for default in _DEFAULT_PORTS.values()]
        expanded_hosts += [c for c in candidates if c not in expanded_hosts]
    expanded_origins: list[str] = []
    for origin in origins:
        candidates = [origin]
        scheme, _, authority = origin.partition("://")
        default = _DEFAULT_PORTS.get(scheme.lower())
        if default and authority.endswith(f":{default}"):
            candidates.append(f"{scheme}://{authority[: -len(default) - 1]}")
        expanded_origins += [c for c in candidates if c not in expanded_origins]
    return expanded_hosts, expanded_origins


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved_settings = settings or get_settings()
    application = FastAPI(
        title=resolved_settings.app_name,
        version=__version__,
        description=(
            "A tenant-aware, policy-enforcing gateway for AI agent tool execution. "
            "This release adds an authenticated MCP Streamable HTTP endpoint and "
            "a governed upstream tool invocation pipeline."
        ),
        docs_url="/docs" if resolved_settings.app_env != "production" else None,
        redoc_url="/redoc" if resolved_settings.app_env != "production" else None,
        openapi_url="/openapi.json" if resolved_settings.app_env != "production" else None,
    )
    application.dependency_overrides[get_settings] = lambda: resolved_settings
    application.add_middleware(RequestContextMiddleware, settings=resolved_settings)
    application.include_router(health_router)
    application.include_router(identity_router)
    application.include_router(local_login_router)
    application.include_router(upstreams_router)
    application.include_router(tools_router)
    application.include_router(grants_router)
    application.include_router(license_router)
    application.include_router(memberships_router)
    application.include_router(audit_router)
    from app.admin_ui import build_router as build_admin_ui_router

    application.include_router(build_admin_ui_router(resolved_settings))

    from app.upstream_secrets.resolver import CredentialResolver

    # One resolver per process: its bounded secret and token caches are shared
    # by the data plane, discovery and the control plane (ADR 0011).
    credential_resolver = CredentialResolver(resolved_settings)
    application.state.credential_resolver = credential_resolver
    mcp_server = None
    if importlib.util.find_spec("mcp") is None:
        if resolved_settings.app_env == "production":
            raise RuntimeError("The pinned MCP SDK dependency is required in production")
        logger.warning(
            "MCP SDK is not installed; the /mcp endpoint is disabled in this environment"
        )
    else:
        from mcp.server.transport_security import TransportSecuritySettings

        from app.mcp_gateway.auth_middleware import MCPAgentAuthenticationMiddleware
        from app.mcp_gateway.server import MCPGateway

        gateway = MCPGateway(
            lambda: getattr(application.state, "session_factory", None),
            resolved_settings,
            credential_resolver,
        )
        mcp_server = gateway.build_server()
        allowed_hosts = resolved_settings.mcp_allowed_hosts or [
            "127.0.0.1:*",
            "localhost:*",
            "[::1]:*",
        ]
        allowed_origins = resolved_settings.mcp_allowed_origins or [
            "http://127.0.0.1:*",
            "http://localhost:*",
            "http://[::1]:*",
        ]
        allowed_hosts, allowed_origins = expand_default_ports(allowed_hosts, allowed_origins)
        transport_security = TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=allowed_hosts,
            allowed_origins=allowed_origins,
        )
        mcp_asgi_app = mcp_server.streamable_http_app(
            streamable_http_path="/",
            stateless_http=True,
            json_response=True,
            max_request_body_size=resolved_settings.mcp_max_request_body_bytes,
            host="0.0.0.0",
            transport_security=transport_security,
        )
        authenticated_mcp_app = MCPAgentAuthenticationMiddleware(
            mcp_asgi_app,
            lambda: getattr(application.state, "session_factory", None),
        )
        application.mount("/mcp", authenticated_mcp_app)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging(resolved_settings.log_level)
        engine, session_factory = create_database_resources(resolved_settings)
        app.state.database_engine = engine
        app.state.session_factory = session_factory
        reconciler: asyncio.Task[None] | None = None
        if (
            mcp_server is not None
            and session_factory is not None
            and resolved_settings.invocation_reconcile_interval_seconds > 0
        ):
            from app.mcp_gateway.reconciler import run_reconciler

            reconciler = asyncio.create_task(
                run_reconciler(
                    session_factory,
                    interval_seconds=resolved_settings.invocation_reconcile_interval_seconds,
                    stale_after_seconds=resolved_settings.invocation_stale_after_seconds,
                ),
                name="asg-invocation-reconciler",
            )
        drift_scheduler: asyncio.Task[None] | None = None
        if (
            mcp_server is not None
            and session_factory is not None
            and resolved_settings.tool_drift_check_interval_seconds > 0
        ):
            from app.governance.discovery import run_drift_scheduler

            drift_scheduler = asyncio.create_task(
                run_drift_scheduler(session_factory, resolved_settings, credential_resolver),
                name="asg-tool-drift-scheduler",
            )
        try:
            if mcp_server is None:
                yield
            else:
                async with AsyncExitStack() as stack:
                    await stack.enter_async_context(mcp_server.session_manager.run())
                    yield
        finally:
            for task in (reconciler, drift_scheduler):
                if task is not None:
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await task
            await engine.dispose()

    application.router.lifespan_context = lifespan
    return application


app = create_app()
