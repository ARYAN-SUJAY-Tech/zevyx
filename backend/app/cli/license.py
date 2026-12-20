"""Show or install the license on the server (ADR 0017).

The console's License page does the same. For example with Docker Compose::

    docker compose exec api python -m app.cli.license show
    docker compose exec api python -m app.cli.license install zevyx-...
"""

from __future__ import annotations

import argparse
import asyncio
import uuid

from app import licensing
from app.api.v1.license import active_organizations, install_key, license_event
from app.core.config import get_settings
from app.database.session import create_database_resources
from app.governance.common import GovernanceError
from app.reasons import explain


async def _run(arguments: argparse.Namespace) -> None:
    engine, factory = create_database_resources(get_settings())
    try:
        async with factory() as session, session.begin():
            if arguments.command == "install":
                try:
                    license_ = await install_key(
                        session, arguments.key, accept_pausing=arguments.accept_pausing
                    )
                except GovernanceError as exc:
                    code = exc.detail["code"]  # type: ignore[index]
                    hint = " (add --accept-pausing to continue)" if "PAUSE" in code else ""
                    raise SystemExit(f"{explain(code)}{hint}.") from None
                for organization_id in await active_organizations(session):
                    session.add(
                        license_event(
                            organization_id,
                            license_,
                            actor_type="system",
                            correlation_id=uuid.uuid4(),
                        )
                    )
                await session.flush()
            status = licensing.status_of(await licensing.load_state(session))
            active = await licensing.count_active_agents(session)
            paused = len(await licensing.paused_agent_ids(session, status))
    finally:
        await engine.dispose()
    if status.mode == "licensed" and status.license is not None:
        print(f"Licensed to {status.license.customer} ({status.license.plan})")
    else:
        print(
            {
                "trial": "Trial",
                "notice": "Trial or license ended",
                "personal": "Personal use only, not licensed for business",
            }[status.mode]
        )
    allowed = status.running_limit if status.mode == "notice" else status.activation_limit
    limit = "no limit" if allowed is None else f"limit {allowed}"
    print(f"Active agents: {active} ({limit}), paused: {paused}")
    if status.ends_at is not None:
        print(f"{'Ended' if status.mode == 'notice' else 'Ends'}: {status.ends_at:%Y-%m-%d}")
    if status.pauses_at is not None:
        print(f"Agents above {licensing.PERSONAL_AGENTS} pause on: {status.pauses_at:%Y-%m-%d}")


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("show", help="show the plan and the number of active agents")
    install = commands.add_parser("install", help="install a license key")
    install.add_argument("key")
    install.add_argument(
        "--accept-pausing", action="store_true", help="install even if it pauses running agents"
    )
    asyncio.run(_run(parser.parse_args()))


if __name__ == "__main__":
    main()
