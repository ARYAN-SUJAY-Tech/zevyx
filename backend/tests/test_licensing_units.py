"""License keys and plan rules, without a database (ADR 0017)."""

from __future__ import annotations

import csv
import importlib.util
import io
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import jwt
import pytest
from conftest import SIGNING_KEY, license_key
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app import licensing
from app.api.v1.audit import _csv_lines
from app.licensing import LicenseKeyError, evaluate, read_key
from app.reasons import REASONS

ROOT = Path(__file__).parents[2]
NOW = datetime(2027, 1, 1, tzinfo=UTC)
DAY = timedelta(days=1)


def test_a_signed_key_gives_its_terms_even_when_an_email_wrapped_it() -> None:
    key = license_key(agents=10, plan="starter", sub="Acme")
    wrapped = "\n".join(key[i : i + 60] for i in range(0, len(key), 60)) + "  \n"
    license_ = read_key(wrapped)
    assert (license_.customer, license_.plan, license_.agents) == ("Acme", "starter", 10)


def test_forged_changed_or_foreign_keys_are_refused() -> None:
    good = license_key(agents=10)
    header, payload, signature = good.removeprefix("zevyx-").split(".")
    _, bigger, _ = license_key(agents=1000).removeprefix("zevyx-").split(".")
    claims = {"iss": "zevyx", "aud": "zevyx-license", "jti": "x", "sub": "x", "plan": "x"}
    claims |= {"agents": None, "exp": 4_000_000_000}
    for bad in (
        license_key(key=Ed25519PrivateKey.generate()),
        f"zevyx-{header}.{bigger}.{signature}",
        f"zevyx-{header}.{payload}.",
        "zevyx-" + jwt.encode(claims, None, algorithm="none"),
        "zevyx-" + jwt.encode(claims, licensing.PUBLIC_KEY, algorithm="HS256"),
        license_key(aud="something-else"),
        license_key(agents=0),
        license_key(agents=True),
        license_key(agents="50"),
        good.removeprefix("zevyx-"),
        "asg_live_not-a-license",
        "zevyx-" + "a" * 10_000,
        "",
    ):
        with pytest.raises(LicenseKeyError):
            read_key(bad)


def _license(agents: int | None, days: float) -> licensing.License:
    return licensing.License("lic-1", "Acme", "starter", agents, NOW + days * DAY)


@pytest.mark.parametrize(
    ("trial_age", "license_", "mode", "activation", "running"),
    [
        (None, None, "trial", 50, None),  # starts with the first active agent
        (29.9, None, "trial", 50, None),
        (30, None, "notice", 3, None),
        (43.9, None, "notice", 3, None),
        (44, None, "personal", 3, 3),
        (400, (10, 5), "licensed", 10, 10),
        (5, (10, 5), "licensed", 10, 10),
        (400, (None, 5), "licensed", None, None),
        (400, (10, -1), "notice", 3, 10),
        (400, (None, -1), "notice", 3, None),
        (400, (10, -14), "personal", 3, 3),
        (10, (80, -1), "trial", 50, None),  # bought and ended within the trial
        (35, (10, -20), "notice", 3, None),
    ],
)
def test_plan_in_force(trial_age, license_, mode, activation, running) -> None:
    started = None if trial_age is None else NOW - trial_age * DAY
    status = evaluate(started, _license(*license_) if license_ else None, NOW)
    assert (status.mode, status.activation_limit, status.running_limit) == (
        mode,
        activation,
        running,
    )
    assert (status.pauses_at is not None) == (mode == "notice")


def test_a_missing_state_row_is_not_a_new_trial() -> None:
    assert licensing.status_of(None).running_limit == licensing.PERSONAL_AGENTS


def test_explanations_match_the_console() -> None:
    source = (ROOT / "admin-ui/src/reasons.ts").read_text()
    assert dict(re.findall(r'^  ([A-Z_]+): "(.*)",$', source, re.M)) == REASONS


def test_csv_cells_never_run_as_formulas() -> None:
    row = ["=HYPERLINK(1)", "+1", "-1", "@x", "\tx", 'a,b\n"c"', None]
    (parsed,) = csv.reader(io.StringIO(_csv_lines([row]).decode(), newline=""))
    assert parsed == ["'=HYPERLINK(1)", "'+1", "'-1", "'@x", "'\tx", 'a,b\n"c"', ""]


def test_no_private_key_is_in_the_repository() -> None:
    files = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    marker = b"-----BEGIN " + b"PRIVATE KEY-----"
    assert files and not [
        f for f in files if (ROOT / f).is_file() and marker in (ROOT / f).read_bytes()
    ]


# --- the vendor's tool -----------------------------------------------------------


@pytest.fixture
def tool(tmp_path, monkeypatch):
    monkeypatch.setenv("ZEVYX_LICENSE_HOME", str(tmp_path / "vendor"))
    spec = importlib.util.spec_from_file_location("license_keys", ROOT / "scripts/license_keys.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def run(*arguments: str) -> None:
        monkeypatch.setattr(sys, "argv", ["license_keys.py", *arguments])
        module.main()

    module.run = run
    return module


def test_issue_renew_and_list(tool, monkeypatch, capsys) -> None:
    tool.run("init")
    assert tool.KEY_FILE.stat().st_mode & 0o777 == 0o600
    public = re.search(r"to: (\S+)", capsys.readouterr().out).group(1)
    with pytest.raises(SystemExit, match="already exists"):
        tool.run("init")
    issue = ["issue", "--customer", "Acme Ltd", "--email", "Ops@acme.example", "--plan"]
    with pytest.raises(SystemExit, match="does not match"):
        tool.run(*issue, "starter")
    monkeypatch.setattr(licensing, "PUBLIC_KEY", public)

    def issued() -> licensing.License:
        return read_key(re.search(r"^zevyx-\S+$", capsys.readouterr().out, re.M).group())

    tool.run(*issue, "starter")
    first = issued()
    assert (first.customer, first.agents) == ("Acme Ltd", 10)
    tool.run(*issue, "starter", "--months", "12")  # a renewal loses no paid days
    assert issued().expires_at == tool.add_months(first.expires_at, 12)
    tool.run(*issue, "growth")  # a new plan starts today
    upgraded = issued()
    assert upgraded.agents == 50 and abs(upgraded.expires_at - first.expires_at) < DAY
    tool.run("list")
    listed = capsys.readouterr().out
    assert listed.count("Acme Ltd") == 1 and "growth" in listed
    assert tool.CUSTOMERS.stat().st_mode & 0o777 == 0o600


def test_months_end_on_a_real_day(tool) -> None:
    assert (
        tool.add_months(datetime(2027, 1, 31, tzinfo=UTC), 1).strftime("%Y-%m-%d") == "2027-02-28"
    )
    assert (
        tool.add_months(datetime(2027, 12, 5, tzinfo=UTC), 1).strftime("%Y-%m-%d") == "2028-01-05"
    )


def test_the_test_key_is_not_the_shipped_one() -> None:
    shipped = re.search(
        r'^PUBLIC_KEY = "([^"]+)"', (ROOT / "backend/app/licensing.py").read_text(), re.M
    ).group(1)
    assert shipped != licensing.PUBLIC_KEY and SIGNING_KEY
