# Copyright (c) 2026 Nathan Zilora
# SPDX-License-Identifier: MIT

"""
The code of the docs, run as it is written.

docs/examples.rst is a sequence: each example uses what those before it made.
Its code blocks are run in that order, in one namespace, in a session on the
fake server, so an example the library no longer fits fails here. Each whole
program of the docs and the README, one that calls asyncio.run, is run too,
logged in to the fake server instead of the one it names. The other blocks are
fragments, and are only compiled.
"""

import ast
import asyncio
import inspect
import re
from collections.abc import Callable
from pathlib import Path
from textwrap import dedent
from types import CodeType
from typing import cast

import jmapy.session
import pytest
from jmapy.auth import BasicLogin
from jmapy.session import JMAPSession, start_session

from tests.fakes import (
    CORE_URN,
    EMAIL,
    MAIL_URN,
    PASSWORD,
    URN,
    FakeQuotaServer,
    run,
    serve,
)

ROOT = Path(__file__).parent.parent
HEADING = re.compile(r"^(.+)\n[=-]{3,}\n", re.MULTILINE)
RST_BLOCK = re.compile(
    r"^\.\. code-block:: python\n\n((?:(?: {3}.*)?\n)+)", re.MULTILINE
)
MARKDOWN_BLOCK = re.compile(r"^```py\n(.*?)^```", re.MULTILINE | re.DOTALL)


def _blocks(text: str, block: re.Pattern[str] = RST_BLOCK) -> list[str]:
    return [dedent(found) for found in cast("list[str]", block.findall(text))]


def _sections(page: Path) -> dict[str, list[str]]:
    """Return the code blocks of `page`, by the heading each is under."""
    parts = HEADING.split(page.read_text())
    return {
        title: _blocks(body)
        for title, body in zip(parts[1::2], parts[2::2], strict=True)
    }


def _compiled(source: str, name: str) -> CodeType:
    code = cast(
        "object", compile(source, name, "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
    )
    assert isinstance(code, CodeType)
    return code


PAGES = sorted((ROOT / "docs").glob("*.rst"))
EXAMPLES = _sections(ROOT / "docs" / "examples.rst")
FRAGMENTS = {
    f"{page.name}:{number}": source
    for page, pattern in [
        *((page, RST_BLOCK) for page in PAGES),
        (ROOT / "README.md", MARKDOWN_BLOCK),
    ]
    for number, source in enumerate(_blocks(page.read_text(), pattern), 1)
}
PROGRAMS = {
    name: source for name, source in FRAGMENTS.items() if "asyncio.run(" in source
}


class Examples:
    """Runs the examples, one after the other, as one script in a session."""

    def __init__(self, session: JMAPSession) -> None:
        self.names: dict[str, object] = {"session": session}
        self.ran: set[str] = set()

    async def run(self, title: str, *between: Callable[[], object]) -> None:
        """
        Run the blocks of the section `title`, in order.

        After each block but the last, the next of `between` is called: what
        happens on the server before the reader goes on, for the test to stage.
        """
        meanwhile = iter(between)
        for place, source in enumerate(EXAMPLES[title]):
            if place:
                _ = next(meanwhile, lambda: None)()
            code = _compiled(source, f"<{title}>")
            # The value of a block that awaits is a coroutine
            result = cast("object", eval(code, self.names))  # noqa: S307
            if inspect.isawaitable(result):
                await result
        self.ran.add(title)


GB = 1_000_000_000


def quotas(server: FakeQuotaServer) -> str:
    """Set three quotas, two of them nearly used up; return the id of the first."""
    storage = server.add_quota(
        "alice@example.com",
        hard_limit=10 * GB,
        used=95 * GB // 10,
        warn_limit=9 * GB,
        types=["Email", "ContactCard"],
    )
    _ = server.add_quota(
        "Messages",
        resource_type="count",
        hard_limit=2000,
        used=1900,
        warn_limit=1600,
        soft_limit=1800,
        types=["Email", "Mailbox"],
    )
    _ = server.add_quota(
        "example.com",
        scope="domain",
        hard_limit=500 * GB,
        used=120 * GB,
    )
    return storage


def test_examples(
    server: FakeQuotaServer,
    capsys: pytest.CaptureFixture[str],
) -> None:
    storage = quotas(server)

    async def scenario(session: JMAPSession) -> None:
        examples = Examples(session)

        # The imports
        await examples.run("Examples")

        await examples.run("Show how full the account is")
        assert capsys.readouterr().out.splitlines() == [
            "alice@example.com: 95% of 10000000000 octets",
            "  nearly full",
            "Messages: 95% of 2000 count",
            "  over the soft limit: the server may refuse some operations",
            "example.com: 24% of 500000000000 octets",
        ]

        await examples.run("Find the room left for mail")
        assert capsys.readouterr().out == "500000000 octets left\n"

        await examples.run("List the quotas, the fullest first")
        assert capsys.readouterr().out.splitlines() == [
            "example.com 120000000000 domain",
            "alice@example.com 9500000000 account",
        ]

        # Between its two blocks, the account stores a little more mail
        await examples.run(
            "Fetch only what changed",
            lambda: server.use(storage, 96 * GB // 10),
        )
        assert capsys.readouterr().out == "alice@example.com now uses 9600000000\n"
        # Its Quota/get took the properties to fetch from the Quota/changes
        assert server.calls("Quota/get")[-1]["#properties"] == {
            "resultOf": server.api_requests[-1]["methodCalls"][0][2],
            "name": "Quota/changes",
            "path": "/updatedProperties",
        }

        await examples.run("Keep the quotas at hand")
        listing = [
            "alice@example.com 9600000000",
            "Messages 1900",
            "example.com 120000000000",
        ]
        assert capsys.readouterr().out.splitlines() == listing * 2

        # None is left out
        assert examples.ran == set(EXAMPLES)

    run(server, scenario)


def test_programs(
    server: FakeQuotaServer,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _ = quotas(server)

    async def main() -> None:
        async with serve(server) as endpoint:

            def on_the_fake(_login: object, *capabilities: object, **options: object):  # noqa: ANN202  # pyright: ignore[reportUnknownParameterType]
                """Start the session a program asks for, on the fake server."""
                options["jmap_session_endpoint"] = endpoint
                return start_session(  # pyright: ignore[reportUnknownVariableType]
                    BasicLogin(EMAIL, PASSWORD),
                    *capabilities,  # pyright: ignore[reportArgumentType]
                    **options,  # pyright: ignore[reportArgumentType]
                )

            # A program imports start_session when it runs, and so gets this one
            monkeypatch.setattr(jmapy.session, "start_session", on_the_fake)
            for name, source in PROGRAMS.items():
                code = _compiled(source, name)
                # It calls asyncio.run itself, so it has a thread of its own
                await asyncio.to_thread(exec, code, {"__name__": "__main__"})

    asyncio.run(main())
    # The README's program and the one that opens docs/usage.rst
    assert list(PROGRAMS) == ["usage.rst:1", "README.md:1"]
    printed = capsys.readouterr().out
    assert printed.count("alice@example.com") == len(PROGRAMS)
    assert "Messages 1900 of 2000 count for Email, Mailbox\n  nearly full" in printed
    # Each asked for the quotas with mail's capability named too
    assert [request["using"] for request in server.api_requests] == [
        [CORE_URN, MAIL_URN, URN],
    ] * len(PROGRAMS)


def test_every_block_compiles() -> None:
    for name, source in FRAGMENTS.items():
        assert _compiled(source, name)


def test_the_blocks_are_found() -> None:
    # Markup this file can't read fails here, instead of leaving code untested
    assert len(EXAMPLES) == 6
    assert all(EXAMPLES.values())
    assert len(EXAMPLES["Fetch only what changed"]) == 2
    assert sum(name.startswith("usage.rst") for name in FRAGMENTS) == 5
    assert sum(name.startswith("index.rst") for name in FRAGMENTS) == 1
