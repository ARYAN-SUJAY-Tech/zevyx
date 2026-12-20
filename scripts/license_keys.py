"""Issue license keys. For the vendor only: it needs the private signing key.

    python scripts/license_keys.py issue --customer "Acme Ltd" --email ops@acme.example --plan starter
    python scripts/license_keys.py list

``issue`` prints a message to send to the customer. Run it again with the same
email to renew: the new period starts when the current one ends. ``--plan``
changes the plan from today.

The signing key and the customer list live in ~/.config/zevyx, never in the
repository. Anyone with the signing key can create licenses, and a lost one
can't be recovered: back it up in a password manager.
"""

from __future__ import annotations

import argparse
import base64
import calendar
import csv
import os
import secrets
import sys
from datetime import UTC, datetime
from pathlib import Path

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app import licensing  # noqa: E402

HOME = Path(os.environ.get("ZEVYX_LICENSE_HOME", Path.home() / ".config/zevyx"))
KEY_FILE = HOME / "license-signing-key.pem"
CUSTOMERS = HOME / "licenses.csv"
FIELDS = ("license_id", "customer", "email", "plan", "agents", "issued", "expires")
PLANS = {"starter": 10, "growth": 50, "business": None}


def write_private(path: Path, data: bytes, flags: int) -> None:
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | flags, 0o600), "wb") as file:
        file.write(data)


def init() -> None:
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    key = Ed25519PrivateKey.generate()
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    try:
        write_private(KEY_FILE, pem, os.O_EXCL)
    except FileExistsError:
        raise SystemExit(
            f"{KEY_FILE} already exists. Replacing it would break every license."
        ) from None
    print(f"Wrote {KEY_FILE}. Back it up now.")
    print(f"Set PUBLIC_KEY in backend/app/licensing.py to: {public_key(key)}")


def public_key(key: Ed25519PrivateKey) -> str:
    return base64.b64encode(key.public_key().public_bytes_raw()).decode()


def customers() -> list[dict[str, str]]:
    if not CUSTOMERS.exists():
        return []
    with CUSTOMERS.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def add_months(start: datetime, months: int) -> datetime:
    year, month = divmod(start.year * 12 + start.month - 1 + months, 12)
    day = min(start.day, calendar.monthrange(year, month + 1)[1])
    return start.replace(year=year, month=month + 1, day=day, hour=23, minute=59, second=59)


def issue(arguments: argparse.Namespace) -> None:
    if not KEY_FILE.exists():
        raise SystemExit(f"{KEY_FILE} is missing. Restore it from your backup.")
    key = serialization.load_pem_private_key(KEY_FILE.read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey) or public_key(key) != licensing.PUBLIC_KEY:
        raise SystemExit("This signing key does not match the product's PUBLIC_KEY.")
    agents: int | None = PLANS[arguments.plan]
    if arguments.agents is not None:
        if arguments.plan != "business" or arguments.agents <= 50:
            raise SystemExit("--agents is only for the business plan, above 50.")
        agents = arguments.agents
    now = datetime.now(UTC).replace(microsecond=0)
    email = arguments.email.strip().lower()
    limit = "unlimited" if agents is None else str(agents)
    # A renewal of the same plan continues from the end of the paid period.
    current = [
        datetime.fromisoformat(row["expires"])
        for row in customers()
        if row["email"] == email and row["plan"] == arguments.plan and row["agents"] == limit
    ]
    start = max([now, *current])
    expires = add_months(start, arguments.months)
    license_id = f"lic-{secrets.token_hex(4)}"
    token = jwt.encode(
        {
            "iss": licensing.ISSUER,
            "aud": licensing.AUDIENCE,
            "jti": license_id,
            "sub": arguments.customer.strip(),
            "plan": arguments.plan,
            "agents": agents,
            "iat": int(now.timestamp()),
            "exp": int(expires.timestamp()),
        },
        key,
        algorithm="EdDSA",
    )
    text = licensing.KEY_PREFIX + token
    license_ = licensing.read_key(text)  # what the customer's gateway will do

    new = not CUSTOMERS.exists()
    with os.fdopen(
        os.open(CUSTOMERS, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600),
        "a",
        newline="",
        encoding="utf-8",
    ) as file:
        writer = csv.writer(file)
        if new:
            writer.writerow(FIELDS)
        writer.writerow(
            (
                license_id,
                license_.customer,
                email,
                license_.plan,
                limit,
                now.isoformat(),
                expires.isoformat(),
            )
        )
    count = "any number of" if agents is None else f"up to {agents}"
    print(
        f"""To: {email}
Subject: Your ZEVYX license

Hello,

Thank you for choosing ZEVYX. Here is the license for {license_.customer}:
{license_.plan.capitalize()} plan, {count} active agents, valid until {expires:%d %B %Y}.

1. Open your ZEVYX console and choose License.
2. Paste the whole key below and choose Install license.

{text}

The key works only as a license. It gives nobody access to your gateway or data.
Reply to this email if you need help.
"""
    )
    print(f"Recorded as {license_id} in {CUSTOMERS}", file=sys.stderr)


def show() -> None:
    latest = {row["email"]: row for row in customers()}  # the last one issued wins
    if not latest:
        print("No licenses yet.")
    now = datetime.now(UTC)
    for row in sorted(latest.values(), key=lambda item: item["expires"]):
        days = (datetime.fromisoformat(row["expires"]) - now).days
        note = "ENDED" if days < 0 else "RENEW SOON" if days <= 14 else ""
        print(
            f"{row['expires'][:10]}  {row['plan']:<9}{row['agents']:>9} agents  "
            f"{row['customer']} <{row['email']}>  {note}".rstrip()
        )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="create the signing key (once, already done)")
    new = commands.add_parser("issue", help="create or renew a customer's license")
    new.add_argument("--customer", required=True, help="company name, shown in their console")
    new.add_argument("--email", required=True)
    new.add_argument("--plan", choices=tuple(PLANS), required=True)
    new.add_argument("--agents", type=int, help="limit for the business plan (default: none)")
    new.add_argument("--months", type=int, choices=range(1, 37), default=1, metavar="1-36")
    commands.add_parser("list", help="show customers, the next to renew first")
    arguments = parser.parse_args()
    {"init": init, "issue": lambda: issue(arguments), "list": show}[arguments.command]()


if __name__ == "__main__":
    main()
