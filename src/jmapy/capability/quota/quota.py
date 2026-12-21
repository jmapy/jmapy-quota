# Copyright (c) 2026 Nathan Zilora
# SPDX-License-Identifier: MIT

from enum import StrEnum
from typing import Any, Self, cast, override

from jmapy.models import ID
from jmapy.orm import (
    ChangesResponse,
    DataType,
    ListReference,
    NullListReference,
    NullReference,
    QueryableData,
    QueryChangableData,
    Reference,
)
from jmapy.orm.base import (
    DEFAULT,
    DEFAULT_ACCOUNT,
    MethodCall,
    MethodChain,
    bind_arg,
)
from jmapy.orm.filtering import FilterCondition
from jmapy.repository import CachableDataType


class Scope(StrEnum):
    """
    Whose usage a quota counts (RFC 9425, section 3.1).

    `ACCOUNT` is the user's own account, `DOMAIN` every account of its domain and
    `GLOBAL` every account of the server. A server should show the last two to
    administrators only (section 8).
    """

    ACCOUNT = "account"
    DOMAIN = "domain"
    GLOBAL = "global"


class ResourceType(StrEnum):
    """
    What a quota's numbers count (RFC 9425, section 3.2).

    `COUNT` is a number of objects, such as 50 emails, and `OCTETS` their size in
    bytes.
    """

    COUNT = "count"
    OCTETS = "octets"


class QuotaChangesResponse(ChangesResponse):
    """
    The result of ``Quota/changes`` (RFC 9425, section 4.3).

    `updated_properties` is ``["used"]`` when only the usage of the `updated`
    quotas changed, with any other property the server counts as changing often,
    and None when more did or the server can't tell. Give it to `Quota.get` as
    its ``properties`` in the same request, to fetch no more than changed.
    """

    # Null when the server can't tell that only `used` changed (RFC 9425,
    # section 4.3). The default reads an answer without it as that too.
    updated_properties: NullListReference[Self, str] = NullListReference[Self, str](
        str, default=None
    )


class Quota(  # pyright: ignore[reportUnsafeMultipleInheritance]
    CachableDataType, QueryableData, QueryChangableData, DataType
):
    """
    A limit on what an account may hold, and how much of it is used (RFC 9425, 4).

    `used` and the limits are in the unit `resource_type` names, and count the
    objects of the data types `types` names, such as ``"Email"``, for the accounts
    `scope` names. At `hard_limit` the server refuses to create or update those
    objects. `soft_limit` and `warn_limit` are lower marks, or None: past the
    first a server may refuse some operations, such as sending, and the second is
    only a warning.

    Quotas are read-only: RFC 9425 has no ``Quota/set``, and leaves setting them
    to the server's administration. ``await session.add_repo(Quota)`` keeps a
    copy of them all.

    A server leaves out of `types` the types of capabilities that the request
    doesn't use, and every quota that then has none (section 4.1): see
    `QuotaCapability`, which has each request use the session's capabilities.
    """

    # The server sets every property: there is no Quota/set to give one to
    # (RFC 9425, section 1), so none can be passed to the constructor.
    id: Reference[Self, ID] = Reference(ID, init=False)  # pyright: ignore[reportIncompatibleVariableOverride]
    resource_type: Reference[Self, ResourceType] = Reference(ResourceType, init=False)
    used: Reference[Self, int] = Reference(int, init=False)
    hard_limit: Reference[Self, int] = Reference(int, init=False)
    scope: Reference[Self, Scope] = Reference(Scope, init=False)
    name: Reference[Self, str] = Reference(str, init=False)
    # Names of the "JMAP Types Names" registry, which other specifications add to
    types: ListReference[Self, str] = ListReference(str, init=False)
    # A quota "MAY contain" these three (RFC 9425, section 4.1): each is None
    # when the server sends null and when it leaves the property out
    warn_limit: NullReference[Self, int] = NullReference(int, init=False)
    soft_limit: NullReference[Self, int] = NullReference(int, init=False)
    description: NullReference[Self, str] = NullReference(str, init=False)
    """
    What the quota is, for a person to read, in the language the session asked
    for (``start_session(accept_language=...)``) if the server has it.
    """

    @override
    @classmethod
    def changes(  # pyright: ignore[reportIncompatibleMethodOverride]
        cls,
        since_state: str | Reference[Any, str],
        max_changes: int | Reference[Any, int] | None = None,
        account_id: ID | Reference[Any, ID] | DEFAULT_ACCOUNT = DEFAULT,
    ) -> MethodChain[QuotaChangesResponse]:
        """
        Get the quotas that changed since `since_state` (``Quota/changes``, 4.3).

        The response is a `QuotaChangesResponse`, whose `updated_properties` says
        whether only the usage changed.
        """
        return MethodChain(
            [
                MethodCall(
                    "Quota/changes",
                    {
                        **bind_arg("accountId", account_id),
                        **bind_arg("sinceState", since_state),
                        **bind_arg("maxChanges", max_changes),
                    },
                    cls.__new_call_id__(),
                    QuotaChangesResponse,
                    None,
                )
            ]
        )

    # The filters of Quota/query (RFC 9425, section 4.4). "scope" and
    # "resourceType" match exactly, so Quota.scope == Scope.ACCOUNT and
    # Quota.resource_type == ResourceType.OCTETS are those. "name" matches a part
    # of the name, which Quota.name == text would send too, looking like the
    # whole of it. "type" matches one of `types`, which == would misname "types".
    @classmethod
    def name_contains(cls, text: str) -> FilterCondition:
        """Match the quotas with `text` in their name (``name``)."""
        return FilterCondition("name", text)

    @classmethod
    def has_type(cls, data_type: str | type[DataType]) -> FilterCondition:
        """Match the quotas that count `data_type`: a type or its name (``type``)."""
        if isinstance(data_type, str):
            return FilterCondition("type", data_type)
        name = cast("str", getattr(data_type, "__data_type_name__", data_type.__name__))
        return FilterCondition("type", name)
