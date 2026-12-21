# Copyright (c) 2026 Nathan Zilora
# SPDX-License-Identifier: MIT

from typing import ClassVar

import pytest
from jmapy.capability.mail import Email
from jmapy.orm import DataType, GetResponse, QueryChangesResponse, QueryResponse, and_
from jmapy.orm.base import DEFAULT
from jmapy.orm.filtering import Comparator, FilterCondition
from pydantic import TypeAdapter, ValidationError

from jmapy.capability.quota.quota import (
    Quota,
    QuotaChangesResponse,
    ResourceType,
    Scope,
)

# What each method sends.


def test_get_asks_for_every_quota() -> None:
    # A null `ids` fetches all the account's quotas at once (RFC 9425, 4.2)
    (call,) = Quota.get().calls
    assert call.method_name == "Quota/get"
    assert call.resp_cls is GetResponse[Quota]
    assert call.args == {"accountId": DEFAULT, "ids": None}


def test_get_by_id_and_property() -> None:
    (call,) = Quota.get(ids=["Q1"], properties=[Quota.used, Quota.hard_limit]).calls
    assert call.args == {
        "accountId": DEFAULT,
        "ids": ["Q1"],
        "properties": ["used", "hardLimit"],
    }


def test_every_property_has_its_name_in_the_rfc() -> None:
    # The property names of RFC 9425, section 4.1, in its order
    properties = [
        Quota.id,
        Quota.resource_type,
        Quota.used,
        Quota.hard_limit,
        Quota.scope,
        Quota.name,
        Quota.types,
        Quota.warn_limit,
        Quota.soft_limit,
        Quota.description,
    ]
    (call,) = Quota.get(properties=properties).calls
    assert call.args["properties"] == [
        "id",
        "resourceType",
        "used",
        "hardLimit",
        "scope",
        "name",
        "types",
        "warnLimit",
        "softLimit",
        "description",
    ]


def test_changes_is_read_as_the_quota_response() -> None:
    (call,) = Quota.changes("78540").calls
    assert call.method_name == "Quota/changes"
    assert call.resp_cls is QuotaChangesResponse
    assert call.args == {"accountId": DEFAULT, "sinceState": "78540"}


def test_changes_with_the_most_to_return() -> None:
    (call,) = Quota.changes("78540", max_changes=20, account_id="u33084183").calls
    assert call.args == {
        "accountId": "u33084183",
        "sinceState": "78540",
        "maxChanges": 20,
    }


class Note(DataType):
    """A type the server knows by another name than the class's."""

    __data_type_name__: ClassVar[str] = "x:Note"


@pytest.mark.parametrize(
    ("condition", "sent"),
    [
        # The four conditions of RFC 9425, section 4.4
        (Quota.name_contains("example.com"), {"name": "example.com"}),
        (Quota.scope == Scope.ACCOUNT, {"scope": "account"}),
        (Quota.scope == Scope.DOMAIN, {"scope": "domain"}),
        (Quota.scope == Scope.GLOBAL, {"scope": "global"}),
        (Quota.resource_type == ResourceType.COUNT, {"resourceType": "count"}),
        (Quota.resource_type == ResourceType.OCTETS, {"resourceType": "octets"}),
        (Quota.has_type("Email"), {"type": "Email"}),
        # A data type stands for its name, as the server knows it
        (Quota.has_type(Email), {"type": "Email"}),
        (Quota.has_type(Note), {"type": "x:Note"}),
    ],
)
def test_filters(condition: FilterCondition, sent: dict[str, str]) -> None:
    (call,) = Quota.query(filter=condition).calls
    assert call.method_name == "Quota/query"
    assert call.resp_cls is QueryResponse
    assert call.args == {"accountId": DEFAULT, "filter": sent}


def test_query_by_several_conditions_sorted() -> None:
    # The sorts a server must support are by name and by used (RFC 9425, 4.4)
    (call,) = Quota.query(
        filter=and_(Quota.scope == Scope.ACCOUNT, Quota.has_type("Email")),
        sort=[Comparator("used", is_ascending=False), Quota.name],
        limit=10,
        calculate_total=True,
    ).calls
    assert call.args == {
        "accountId": DEFAULT,
        "filter": {
            "operator": "AND",
            "conditions": [{"scope": "account"}, {"type": "Email"}],
        },
        "sort": [{"property": "used", "isAscending": False}, {"property": "name"}],
        "limit": 10,
        "calculateTotal": True,
    }


def test_query_changes() -> None:
    (call,) = Quota.query_changes(
        "78540",
        filter=Quota.name_contains("bob"),
        sort=[Quota.used],
        max_changes=50,
    ).calls
    assert call.method_name == "Quota/queryChanges"
    assert call.resp_cls is QueryChangesResponse[Quota]
    assert call.args == {
        "accountId": DEFAULT,
        "filter": {"name": "bob"},
        "sort": [{"property": "used"}],
        "sinceQueryState": "78540",
        "maxChanges": 50,
    }


def test_quotas_are_read_only() -> None:
    # RFC 9425 defines /get, /changes, /query and /queryChanges, and leaves
    # setting quotas to the server's administration (section 1)
    assert not hasattr(Quota, "set")
    assert not hasattr(Quota, "copy")


# What the models read.

STALWART_QUOTA = {
    "id": "a",
    "resourceType": "octets",
    "used": 828,
    "warnLimit": None,
    "softLimit": None,
    "hardLimit": 1000000,
    "scope": "account",
    "name": "alice@example.org",
    "description": None,
    "types": ["Email", "SieveScript", "FileNode", "CalendarEvent", "ContactCard"],
}
"""
A quota as Stalwart 1.3.0 answered Quota/get (2026-12-16), for a request that
used the mail, sieve, filenode, calendars and contacts capabilities.
"""


def test_read_a_quota_as_stalwart_sends_it() -> None:
    answer = TypeAdapter(GetResponse[Quota]).validate_python(
        {"accountId": "b", "state": "n", "list": [STALWART_QUOTA], "notFound": []},
    )
    (quota,) = answer.list
    assert answer.state == "n"
    assert quota.id == "a"
    assert quota.resource_type is ResourceType.OCTETS
    assert (quota.used, quota.hard_limit) == (828, 1000000)
    assert (quota.warn_limit, quota.soft_limit) == (None, None)
    assert quota.scope is Scope.ACCOUNT
    assert quota.name == "alice@example.org"
    assert quota.description is None
    assert quota.types == [
        "Email",
        "SieveScript",
        "FileNode",
        "CalendarEvent",
        "ContactCard",
    ]


def test_read_a_quota_without_what_it_may_leave_out() -> None:
    # warnLimit, softLimit and description are ones a quota "MAY contain"
    # (RFC 9425, section 4.1): a server may leave them out, not only send null
    quota = TypeAdapter(Quota).validate_python(
        {
            "id": "Q1",
            "resourceType": "count",
            "used": 3,
            "hardLimit": 50,
            "scope": "domain",
            "name": "example.com",
            "types": ["Email"],
        },
    )
    assert (quota.warn_limit, quota.soft_limit, quota.description) == (None,) * 3
    assert quota.scope is Scope.DOMAIN


@pytest.mark.parametrize("scope", ["account", "domain", "global"])
@pytest.mark.parametrize("resource_type", ["count", "octets"])
def test_read_every_scope_and_resource_type(scope: str, resource_type: str) -> None:
    # The values of RFC 9425, sections 3.1 and 3.2
    quota = TypeAdapter(Quota).validate_python(
        {**STALWART_QUOTA, "scope": scope, "resourceType": resource_type},
    )
    assert quota.scope == Scope(scope)
    assert quota.resource_type == ResourceType(resource_type)


def test_a_scope_the_rfc_does_not_have_is_refused() -> None:
    # The sets are closed: RFC 9425 has no registry for a server to add to
    with pytest.raises(ValidationError):
        _ = TypeAdapter(Quota).validate_python({**STALWART_QUOTA, "scope": "tenant"})


def test_read_only_the_properties_asked_for() -> None:
    # The second response of RFC 9425, section 5.2
    quota = TypeAdapter(Quota).validate_python(
        {"id": "2a06df0d-9865-4e74-a92f-74dcc814270e", "used": 1246},
    )
    assert quota.used == 1246
    assert quota.value_of(Quota.hard_limit) is None
    with pytest.raises(TypeError):
        _ = quota.hard_limit


def test_a_property_the_rfc_does_not_have_is_kept() -> None:
    quota = TypeAdapter(Quota).validate_python({**STALWART_QUOTA, "isShared": True})
    assert quota.to_dict()["isShared"] is True


CHANGES = {
    "accountId": "u33084183",
    "oldState": "78540",
    "newState": "78542",
    "hasMoreChanges": False,
    "created": [],
    "updated": ["2a06df0d-9865-4e74-a92f-74dcc814270e"],
    "destroyed": [],
}
"""The Quota/changes response of RFC 9425, section 5.2, less updatedProperties."""


def test_read_changes_of_the_usage_only() -> None:
    answer = TypeAdapter(QuotaChangesResponse).validate_python(
        {**CHANGES, "updatedProperties": ["used"]},
    )
    assert answer.updated == ["2a06df0d-9865-4e74-a92f-74dcc814270e"]
    assert answer.updated_properties == ["used"]
    assert (answer.old_state, answer.new_state) == ("78540", "78542")
    assert not answer.has_more_changes


@pytest.mark.parametrize("extra", [{"updatedProperties": None}, {}])
def test_read_changes_the_server_cannot_narrow(extra: dict[str, None]) -> None:
    # Null when the server can't tell that only `used` changed (RFC 9425, 4.3);
    # a server without the property is read as saying the same
    answer = TypeAdapter(QuotaChangesResponse).validate_python({**CHANGES, **extra})
    assert answer.updated_properties is None
