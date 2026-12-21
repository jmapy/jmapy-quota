# Copyright (c) 2026 Nathan Zilora
# SPDX-License-Identifier: MIT

from jmapy.capability.mail import Mailbox
from jmapy.session import JMAPSession

from jmapy.capability.quota import (
    Quota,
    QuotaAccountSettings,
    QuotaCapability,
    QuotaSessionSettings,
)
from jmapy.capability.quota import __all__ as exported
from tests.fakes import ACCOUNT, URN, FakeQuotaServer, run


def test_the_capability() -> None:
    assert QuotaCapability.URN == "urn:ietf:params:jmap:quota"
    assert tuple(QuotaCapability.DATA_TYPES) == (Quota,)
    assert set(exported) == {
        "Quota",
        "QuotaAccountSettings",
        "QuotaCapability",
        "QuotaChangesResponse",
        "QuotaSessionSettings",
        "ResourceType",
        "Scope",
    }


def test_the_session_runs_the_capability(server: FakeQuotaServer) -> None:
    async def scenario(session: JMAPSession) -> None:
        capability = session.capabilities[URN]
        assert isinstance(capability, QuotaCapability)
        assert capability.session is session
        # Both of the capability's values are empty objects (RFC 9425, 2.1)
        assert capability.settings == QuotaSessionSettings()
        assert capability.account_settings(ACCOUNT) == QuotaAccountSettings()
        assert session.primary_account(QuotaCapability) == ACCOUNT

    run(server, scenario)


def test_only_the_quota_calls_of_a_request_are_made_to_refer_to_types(
    server: FakeQuotaServer,
) -> None:
    # A call of another capability's is left as it was built
    async def scenario(session: JMAPSession) -> None:
        chain = Mailbox.get().then(Quota.get()).then(Quota.query())
        session.capability(QuotaCapability).check_request(chain)
        mailbox_get, quota_get, quota_query = chain.calls
        assert mailbox_get.refers_to == ()
        assert quota_get.refers_to == quota_query.refers_to
        # Every data type of the session: mail's, core's and its own
        assert {"Email", "Mailbox", "Thread", "Quota"} <= set(quota_get.refers_to)

    run(server, scenario)
