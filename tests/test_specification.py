# Copyright (c) 2026 Nathan Zilora
# SPDX-License-Identifier: MIT

"""
The examples of RFC 9425, each as a test.

Section 5 prints two exchanges: fetching an account's quotas (5.1), and asking
what changed and fetching only that (5.2). For each request, the library builds
the same request: `sent` gives a chain's calls as they go to the server, to
compare with the example's JSON whole. For each response, `read` reads it as
the answers to that chain's calls. The JSON here is copied from the RFC, not
written from the library's classes, so a name the library has wrong fails.
"""

from typing import Any, cast

from jmapy.orm.base import DEFAULT_ACCOUNT, AnyChain, MethodChain
from pydantic import TypeAdapter

from jmapy.capability.quota import Quota, ResourceType, Scope

type JSON = dict[str, Any]

ACCOUNT = "u33084183"
"""The account of the RFC's examples."""


def sent(chain: AnyChain, account: str) -> list[list[object]]:
    """
    Return the calls of `chain` as a request sends them: its methodCalls.

    In `account` where a call names none, as a session fills in. The call ids
    are "0", "1" and so on, in the result references too, as the RFC's examples
    number them: jmapy's own are random, and a client may use any (RFC 8620,
    section 3.2).
    """
    ids = {call.call_id: str(place) for place, call in enumerate(chain.calls)}
    return [
        [
            call.method_name,
            {
                # A result reference is the value of an argument named "#..."
                key: {**value, "resultOf": ids[value["resultOf"]]}
                if key.startswith("#")
                else account
                if isinstance(value, DEFAULT_ACCOUNT)
                else value
                for key, value in call.args.items()  # pyright: ignore[reportAny]
            },
            ids[call.call_id],
        ]
        for call in chain.calls
    ]


def read[*Ts](chain: MethodChain[*Ts], responses: list[list[object]]) -> tuple[*Ts]:
    """
    Read an example's responses, its methodResponses, as the answers to `chain`.

    Each is read as the response of the call in its place, so the example must
    answer every call, in order.
    """
    answers: list[object] = []
    for call, response in zip(chain.calls, responses, strict=True):
        name, args, _ = response
        assert name == call.method_name
        answer = cast("object", TypeAdapter(call.resp_cls).validate_python(args))
        answers.append(answer)
    return cast("tuple[*Ts]", tuple(answers))


def test_fetching_quotas() -> None:
    # RFC 9425, section 5.1: "Request fetching all quotas related to an account"
    chain = Quota.get()
    assert sent(chain, ACCOUNT) == [
        ["Quota/get", {"accountId": "u33084183", "ids": None}, "0"],
    ]

    # Its response. The RFC prints the first quota whole, with its description
    # wrapped over three lines, and the second with "..." for all but two of
    # its properties; the "..." that stands for further quotas is left out here.
    # The names in "types" are the RFC's own: the registered ones are "Email",
    # "CalendarEvent" and "ContactCard", and a server sends those.
    (got,) = read(
        chain,
        [
            [
                "Quota/get",
                {
                    "accountId": "u33084183",
                    "state": "78540",
                    "list": [
                        {
                            "id": "2a06df0d-9865-4e74-a92f-74dcc814270e",
                            "resourceType": "count",
                            "used": 1056,
                            "warnLimit": 1600,
                            "softLimit": 1800,
                            "hardLimit": 2000,
                            "scope": "account",
                            "name": "bob@example.com",
                            "description": (
                                "Personal account usage. When the soft limit is "
                                "reached, the user is not allowed to send mails or "
                                "create contacts and calendar events anymore."
                            ),
                            "types": ["Mail", "Calendar", "Contact"],
                        },
                        {
                            "id": "3b06df0e-3761-4s74-a92f-74dcc963501x",
                            "resourceType": "octets",
                        },
                    ],
                    "notFound": [],
                },
                "0",
            ],
        ],
    )
    assert (got.account_id, got.state, got.not_found) == ("u33084183", "78540", [])
    personal, second = got.list
    assert personal.id == "2a06df0d-9865-4e74-a92f-74dcc814270e"
    assert personal.resource_type is ResourceType.COUNT
    assert personal.used == 1056
    assert personal.warn_limit == 1600
    assert personal.soft_limit == 1800
    assert personal.hard_limit == 2000
    assert personal.scope is Scope.ACCOUNT
    assert personal.name == "bob@example.com"
    assert personal.description is not None
    assert personal.description.startswith("Personal account usage. When the soft")
    assert personal.description.endswith("contacts and calendar events anymore.")
    assert personal.types == ["Mail", "Calendar", "Contact"]
    assert second.id == "3b06df0e-3761-4s74-a92f-74dcc963501x"
    assert second.resource_type is ResourceType.OCTETS


def test_requesting_latest_quota_changes() -> None:
    # RFC 9425, section 5.2: "Request fetching the changes for a specific
    # quota". The Quota/get takes its ids and its properties from the
    # Quota/changes before it, so only what changed is fetched.
    chain = Quota.changes(
        "78540",
        max_changes=20,
    ).then(
        lambda changed: Quota.get(
            changed.updated,
            properties=changed.updated_properties,
        )
    )
    assert sent(chain, ACCOUNT) == [
        [
            "Quota/changes",
            {"accountId": "u33084183", "sinceState": "78540", "maxChanges": 20},
            "0",
        ],
        [
            "Quota/get",
            {
                "accountId": "u33084183",
                "#ids": {
                    "resultOf": "0",
                    "name": "Quota/changes",
                    "path": "/updated",
                },
                "#properties": {
                    "resultOf": "0",
                    "name": "Quota/changes",
                    "path": "/updatedProperties",
                },
            },
            "1",
        ],
    ]

    # Its response, whole
    changes, got = read(
        chain,
        [
            [
                "Quota/changes",
                {
                    "accountId": "u33084183",
                    "oldState": "78540",
                    "newState": "78542",
                    "hasMoreChanges": False,
                    "updatedProperties": ["used"],
                    "created": [],
                    "updated": ["2a06df0d-9865-4e74-a92f-74dcc814270e"],
                    "destroyed": [],
                },
                "0",
            ],
            [
                "Quota/get",
                {
                    "accountId": "u33084183",
                    "state": "10826",
                    "list": [
                        {"id": "2a06df0d-9865-4e74-a92f-74dcc814270e", "used": 1246},
                    ],
                    "notFound": [],
                },
                "1",
            ],
        ],
    )
    assert (changes.old_state, changes.new_state) == ("78540", "78542")
    assert not changes.has_more_changes
    assert changes.updated_properties == ["used"]
    assert (changes.created, changes.destroyed) == ([], [])
    assert changes.updated == ["2a06df0d-9865-4e74-a92f-74dcc814270e"]
    assert (got.state, got.not_found) == ("10826", [])
    (quota,) = got.list
    assert quota.id == "2a06df0d-9865-4e74-a92f-74dcc814270e"
    assert quota.used == 1246
