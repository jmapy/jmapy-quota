# Copyright (c) 2026 Nathan Zilora
# SPDX-License-Identifier: MIT

from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from typing import ClassVar, override

from jmapy.capability.base import CapabilityType
from jmapy.orm import DataType
from jmapy.orm.base import AnyChain
from jmapy.session import JMAPSession
from pydantic import BaseModel

from jmapy.capability.quota.quota import (
    Quota,
    QuotaChangesResponse,
    ResourceType,
    Scope,
)

__all__ = (
    "Quota",
    "QuotaAccountSettings",
    "QuotaCapability",
    "QuotaChangesResponse",
    "QuotaSessionSettings",
    "ResourceType",
    "Scope",
)


class QuotaSessionSettings(BaseModel):
    """The capability in the session's capabilities: empty (RFC 9425, 2.1)."""


class QuotaAccountSettings(BaseModel):
    """The capability in an account's accountCapabilities: empty (RFC 9425, 2.1)."""


class QuotaCapability[S: JMAPSession](
    CapabilityType[S, QuotaSessionSettings, QuotaAccountSettings]
):
    """
    The JMAP Quotas capability (``urn:ietf:params:jmap:quota``, RFC 9425).

    Start a session with it to use `Quota`, and with the capabilities whose
    quotas matter, such as jmapy-mail's ``MailCapability``. A server lists in a
    quota's `types` only the data types of the capabilities that the request
    uses, and leaves out a quota none of whose types are left (section 4.1). So
    every request with a ``Quota`` call uses each capability the session was
    started with that the server has, and the quotas are those of their types.
    A session with this capability alone gets no quota from a server that
    follows the rule, as Stalwart 1.3 does.

    The capability has no settings: both of its objects in the session resource
    are empty.
    """

    URN: ClassVar[str] = "urn:ietf:params:jmap:quota"
    SessionInformation: ClassVar[type[BaseModel]] = QuotaSessionSettings
    AccountInformation: ClassVar[type[BaseModel]] = QuotaAccountSettings
    # Each type the session sends a request about names this capability in it.
    DATA_TYPES: Sequence[type[DataType]] = (Quota,)

    def __init__(self, session: S) -> None:  # pyright: ignore[reportMissingSuperCall]
        self.session: S = session

    @asynccontextmanager
    async def lifespan(self) -> AsyncGenerator[None]:
        yield

    @override
    def check_request(self, methods: AnyChain) -> None:
        """
        Have a request with a ``Quota`` call use the session's other capabilities.

        The server tells which data types the client knows from the request's
        ``using`` (RFC 9425, section 4.1), and jmapy names there only the
        capabilities of a request's own calls. So each ``Quota`` call is made to
        refer to every data type of the session whose capability the server has,
        which puts those capabilities in ``using``. Nothing is refused.
        """
        registry = self.session.type_registry
        known = tuple(
            sorted(name for name, urn in registry.items() if self.session.supports(urn))
        )
        for index, call in enumerate(methods.calls):
            data_type = call.method_name.split("/", 1)[0]
            if registry.get(data_type) == self.URN:
                # The session builds `using` from the calls after this check.
                methods.calls[index] = call._replace(refers_to=known)
