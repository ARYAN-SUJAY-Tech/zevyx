"""Plans, license keys and the active-agent limit (ADR 0017).

A license key is a token signed with the vendor's Ed25519 private key. The
gateway checks it with the public key below, on the customer's own server:
nothing is ever sent anywhere. The stored key is verified again on each use, so
editing the database row doesn't change a plan.

Without a key, an installation runs a 30-day trial from its first active agent,
then 14 days' notice, then the personal plan. Agents above the limit are
*paused*: their calls are refused and audited, and nothing is deleted.
"""

from __future__ import annotations

import base64
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any, Literal

import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import Agent, LicenseState, Organization

logger = logging.getLogger("asg.licensing")

# Verifies license keys. The private half never enters the repository.
PUBLIC_KEY = "TrVbWpIdL+CVLO12DjMHQrYYxG9yPc8xzsU1uieCbQo="

KEY_PREFIX = "zevyx-"
ISSUER = "zevyx"
AUDIENCE = "zevyx-license"
MAX_KEY_LENGTH = 4_000

TRIAL = timedelta(days=30)
NOTICE = timedelta(days=14)
TRIAL_AGENTS = 50
PERSONAL_AGENTS = 3

PAUSED_REASON = "AGENT_PAUSED_BY_LICENSE"

Mode = Literal["trial", "licensed", "notice", "personal"]


class LicenseKeyError(ValueError):
    """The text is not a license key issued for this product."""


@dataclass(frozen=True, slots=True)
class License:
    license_id: str
    customer: str
    plan: str
    agents: int | None  # None: no limit
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class LicenseStatus:
    mode: Mode
    # Agents that may be active before another activation is refused.
    activation_limit: int | None
    # Agents that keep running; the rest are paused.
    running_limit: int | None
    # When the trial or license ends, or ended.
    ends_at: datetime | None
    # Set during notice: when agents above the personal limit are paused.
    pauses_at: datetime | None
    license: License | None


def read_key(text: str) -> License:
    """Verify a key's signature and return its terms. It may have expired."""
    compact = "".join(text.split())  # email clients wrap long lines
    if len(compact) > MAX_KEY_LENGTH or not compact.startswith(KEY_PREFIX):
        raise LicenseKeyError("not a license key")
    return _verify(compact.removeprefix(KEY_PREFIX), PUBLIC_KEY)


@lru_cache(maxsize=8)
def _verify(token: str, public_key: str) -> License:
    try:
        claims: dict[str, Any] = jwt.decode(
            token,
            Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key)),
            algorithms=["EdDSA"],
            issuer=ISSUER,
            audience=AUDIENCE,
            # Expiry is a state with its own rules here, not a bad key; and a
            # server clock a little behind ours must not reject a new one.
            options={
                "require": ["exp", "iss", "aud", "jti", "sub"],
                "verify_exp": False,
                "verify_iat": False,
            },
        )
        agents = claims["agents"]
        if agents is not None and (type(agents) is not int or agents < 1):
            raise ValueError("invalid agent limit")
        return License(
            license_id=str(claims["jti"]),
            customer=str(claims["sub"]),
            plan=str(claims["plan"]),
            agents=agents,
            expires_at=datetime.fromtimestamp(claims["exp"], UTC),
        )
    except (jwt.PyJWTError, KeyError, ValueError, TypeError, OverflowError) as exc:
        raise LicenseKeyError("not a valid license key") from exc


def evaluate(
    trial_started_at: datetime | None, license_: License | None, now: datetime
) -> LicenseStatus:
    """Decide the plan in force. Pure, so every date rule is testable."""
    if license_ is not None and now < license_.expires_at:
        return LicenseStatus(
            "licensed", license_.agents, license_.agents, license_.expires_at, None, license_
        )
    # Whatever ended within the notice period still keeps its agents running.
    ended: list[tuple[datetime, int | None]] = []
    if license_ is not None and now < license_.expires_at + NOTICE:
        ended.append((license_.expires_at, license_.agents))
    trial_ends_at = trial_started_at + TRIAL if trial_started_at is not None else None
    # The trial limits new activations only, so an installation that had more
    # agents before license keys existed keeps them all until the notice ends.
    if trial_ends_at is None or now < trial_ends_at:
        return LicenseStatus("trial", TRIAL_AGENTS, None, trial_ends_at, None, license_)
    if now < trial_ends_at + NOTICE:
        ended.append((trial_ends_at, None))
    if ended:
        last = max(moment for moment, _ in ended)
        return LicenseStatus(
            "notice",
            PERSONAL_AGENTS,
            _largest([PERSONAL_AGENTS, *(limit for _, limit in ended)]),
            last,
            last + NOTICE,
            license_,
        )
    return LicenseStatus("personal", PERSONAL_AGENTS, PERSONAL_AGENTS, None, None, license_)


def _largest(limits: list[int | None]) -> int | None:
    known = [limit for limit in limits if limit is not None]
    return max(known) if len(known) == len(limits) else None


async def load_state(session: AsyncSession, *, lock: bool = False) -> LicenseState | None:
    statement = select(LicenseState).where(LicenseState.id == 1)
    if lock:
        # Serializes activations, so two at once can't both take the last place.
        statement = statement.with_for_update().execution_options(populate_existing=True)
    state: LicenseState | None = await session.scalar(statement)
    return state


def status_of(state: LicenseState | None, now: datetime | None = None) -> LicenseStatus:
    now = now or datetime.now(UTC)
    if state is None:  # the migration creates it: a missing row is never a new trial
        return LicenseStatus("personal", PERSONAL_AGENTS, PERSONAL_AGENTS, None, None, None)
    license_ = None
    if state.license_key is not None:
        try:
            license_ = read_key(state.license_key)
        except LicenseKeyError:
            logger.warning("The stored license key is not valid and is ignored")
    return evaluate(state.trial_started_at, license_, now)


def _active_agents() -> Select[tuple[uuid.UUID]]:
    return (
        select(Agent.id)
        .join(Organization, Organization.id == Agent.organization_id)
        .where(Agent.status == "active", Organization.status == "active")
    )


async def count_active_agents(session: AsyncSession) -> int:
    """Active agents in the whole installation: the number a plan is sold by."""
    return await session.scalar(select(func.count()).select_from(_active_agents().subquery())) or 0


async def paused_agent_ids(
    session: AsyncSession, status: LicenseStatus, *, only: uuid.UUID | None = None
) -> set[uuid.UUID]:
    """Active agents above the running limit, or whether ``only`` is one of them.

    Agents an owner chose to keep come first, then the longest active.
    """
    if status.running_limit is None:
        return set()
    above = (
        _active_agents()
        .order_by(
            Agent.license_priority_at.desc().nulls_last(),
            Agent.activated_at.asc().nulls_last(),
            Agent.id,
        )
        .offset(status.running_limit)
        .subquery()
    )
    statement = select(above.c.id)
    if only is not None:
        statement = statement.where(above.c.id == only)
    return set((await session.scalars(statement)).all())


async def is_agent_paused(
    session: AsyncSession, agent_id: uuid.UUID, now: datetime | None = None
) -> bool:
    status = status_of(await load_state(session), now)
    return bool(await paused_agent_ids(session, status, only=agent_id))
