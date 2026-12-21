# Copyright (c) 2026 Nathan Zilora
# SPDX-License-Identifier: MIT

"""
Quota scenarios, run through jmapy against the fake server.

Each starts a session the way an application does, so the requests this
library builds go over HTTP and their answers come back through its models.
"""

import pytest
from jmapy.capability.mail import Email, Mailbox, MailCapability
from jmapy.capability.principals import PrincipalsCapability
from jmapy.errors import JMAPYMethodError
from jmapy.orm import and_, not_, or_
from jmapy.orm.filtering import Comparator, FilterCondition, FilterOperator
from jmapy.session import JMAPSession

from jmapy.capability.quota import Quota, QuotaCapability, ResourceType, Scope
from tests.fakes import (
    CORE_URN,
    MAIL_URN,
    URN,
    FakeQuotaServer,
    eventually,
    pushing,
    run,
)

GB = 1_000_000_000


def three_quotas(server: FakeQuotaServer) -> tuple[str, str, str]:
    """Set a storage quota, a quota on the number of emails, and the domain's."""
    storage = server.add_quota(
        "alice@example.com",
        hard_limit=10 * GB,
        used=4 * GB,
        warn_limit=9 * GB,
        description="Storage for mail and contacts.",
        types=["Email", "ContactCard"],
    )
    messages = server.add_quota(
        "Messages",
        resource_type="count",
        hard_limit=2000,
        used=1056,
        warn_limit=1600,
        soft_limit=1800,
        types=["Email", "Mailbox"],
    )
    domain = server.add_quota(
        "example.com",
        scope="domain",
        hard_limit=500 * GB,
        used=120 * GB,
    )
    return storage, messages, domain


def test_show_how_full_the_account_is(server: FakeQuotaServer) -> None:
    # What most programs want of quotas: each limit, and how near it is
    _ = three_quotas(server)

    async def scenario(session: JMAPSession) -> None:
        response = await session.execute(Quota.get())
        quotas = response.expect_first().list
        lines = [
            f"{quota.name}: {quota.used / quota.hard_limit:.0%} of "
            + f"{quota.hard_limit} {quota.resource_type}"
            for quota in quotas
        ]
        assert lines == [
            "alice@example.com: 40% of 10000000000 octets",
            "Messages: 53% of 2000 count",
            "example.com: 24% of 500000000000 octets",
        ]
        storage, messages, domain = quotas
        assert storage.resource_type is ResourceType.OCTETS
        assert storage.scope is Scope.ACCOUNT
        assert (storage.warn_limit, storage.soft_limit) == (9 * GB, None)
        assert storage.description == "Storage for mail and contacts."
        assert messages.resource_type is ResourceType.COUNT
        assert (messages.warn_limit, messages.soft_limit) == (1600, 1800)
        assert messages.description is None
        assert domain.scope is Scope.DOMAIN

    run(server, scenario)


def test_an_account_without_a_quota_has_none(server: FakeQuotaServer) -> None:
    # As on Stalwart, where an account has none until an administrator sets one
    async def scenario(session: JMAPSession) -> None:
        response = await session.execute(Quota.get().then(Quota.query()))
        got, found = response.expect_all()
        assert got.list == []
        assert found.ids == []

    run(server, scenario)


def test_a_quota_lists_the_types_the_session_knows(server: FakeQuotaServer) -> None:
    # The server leaves out the types of capabilities the request doesn't use,
    # and a quota none of whose types are left (RFC 9425, section 4.1). The
    # session has mail's capability and not contacts', which the server has too.
    storage, messages, _ = three_quotas(server)
    contacts = server.add_quota("Contacts", hard_limit=GB, types=["ContactCard"])

    async def scenario(session: JMAPSession) -> None:
        response = await session.execute(
            Quota.get([storage, messages, contacts]).then(Quota.query())
        )
        got, found = response.expect_all()
        assert [quota.types for quota in got.list] == [["Email"], ["Email", "Mailbox"]]
        assert got.not_found == [contacts]
        assert contacts not in found.ids
        # Each request with a Quota call names the session's capabilities
        (request,) = server.api_requests
        assert request["using"] == [CORE_URN, MAIL_URN, URN]

    run(server, scenario)


def test_a_session_with_the_capability_alone_is_given_no_quota(
    server: FakeQuotaServer,
) -> None:
    # No type of any quota is of a capability such a request uses (RFC 9425,
    # section 4.1). Stalwart 1.3 answers the same.
    _ = three_quotas(server)

    async def scenario(session: JMAPSession) -> None:
        response = await session.execute(Quota.get())
        assert response.expect_first().list == []
        (request,) = server.api_requests
        assert request["using"] == [CORE_URN, URN]

    run(server, scenario, QuotaCapability)


def test_a_capability_the_server_lacks_is_not_named(server: FakeQuotaServer) -> None:
    # A server refuses the whole of a request that names a capability it hasn't
    # (RFC 8620, section 3.6.1), so a session started with one names the others
    storage, _, _ = three_quotas(server)

    async def scenario(session: JMAPSession) -> None:
        assert not session.supports(PrincipalsCapability)
        response = await session.execute(Quota.get([storage]))
        assert response.expect_first().list[0].types == ["Email"]
        (request,) = server.api_requests
        assert request["using"] == [CORE_URN, MAIL_URN, URN]

    run(server, scenario, QuotaCapability, MailCapability, PrincipalsCapability)


def test_get_some_properties_of_some_quotas(server: FakeQuotaServer) -> None:
    storage, messages, _ = three_quotas(server)

    async def scenario(session: JMAPSession) -> None:
        response = await session.execute(
            Quota.get(
                [messages, "gone", storage],
                properties=[Quota.used, Quota.hard_limit],
            )
        )
        got = response.expect_first()
        assert [(q.id, q.used, q.hard_limit) for q in got.list] == [
            (messages, 1056, 2000),
            (storage, 4 * GB, 10 * GB),
        ]
        assert got.not_found == ["gone"]
        # What wasn't asked for isn't there to read
        assert got.list[0].value_of(Quota.name) is None

    run(server, scenario)


@pytest.mark.parametrize(
    ("condition", "names"),
    [
        (Quota.name_contains("example"), ["alice@example.com", "example.com"]),
        (Quota.name_contains("Example"), []),
        (Quota.scope == Scope.ACCOUNT, ["alice@example.com", "Messages"]),
        (Quota.scope == Scope.DOMAIN, ["example.com"]),
        (Quota.scope == Scope.GLOBAL, []),
        (Quota.resource_type == ResourceType.COUNT, ["Messages"]),
        (
            Quota.resource_type == ResourceType.OCTETS,
            ["alice@example.com", "example.com"],
        ),
        (Quota.has_type(Mailbox), ["Messages"]),
        (Quota.has_type(Email), ["alice@example.com", "Messages", "example.com"]),
        # A type of a capability the session hasn't is in no quota it is given
        (Quota.has_type("ContactCard"), []),
        (
            and_(Quota.scope == Scope.ACCOUNT, Quota.has_type(Mailbox)),
            ["Messages"],
        ),
        (
            or_(Quota.scope == Scope.DOMAIN, Quota.name_contains("Mess")),
            ["Messages", "example.com"],
        ),
        (not_(Quota.resource_type == ResourceType.OCTETS), ["Messages"]),
        (Quota.scope != Scope.ACCOUNT, ["example.com"]),
        # Every condition of one FilterCondition must match (RFC 9425, 4.4)
        (None, ["alice@example.com", "Messages", "example.com"]),
    ],
)
def test_find_quotas(
    server: FakeQuotaServer,
    condition: FilterCondition | FilterOperator | None,
    names: list[str],
) -> None:
    _ = three_quotas(server)

    async def scenario(session: JMAPSession) -> None:
        response = await session.execute(
            Quota.query(filter=condition).then(
                lambda found: Quota.get(found.ids, properties=[Quota.name])
            )
        )
        _, got = response.expect_all()
        assert [quota.name for quota in got.list] == names

    run(server, scenario)


def test_sort_the_fullest_first(server: FakeQuotaServer) -> None:
    # By `used` and by `name`, the two sorts of RFC 9425, section 4.4
    storage, messages, domain = three_quotas(server)

    async def scenario(session: JMAPSession) -> None:
        response = await session.execute(
            Quota.query(sort=[Comparator("used", is_ascending=False)])
            .then(Quota.query(sort=[Quota.used]))
            .then(Quota.query(sort=[Quota.name]))
        )
        fullest, emptiest, by_name = response.expect_all()
        assert fullest.ids == [domain, storage, messages]
        assert emptiest.ids == [messages, storage, domain]
        # "Messages" before "alice@...": capitals first, with no collation asked for
        assert by_name.ids == [messages, storage, domain]

        # The server sorts by nothing else, as Stalwart 1.3 doesn't
        response = await session.execute(Quota.query(sort=[Quota.hard_limit]))
        with pytest.raises(JMAPYMethodError) as error:
            _ = response.expect_first()
        assert (error.value.type, error.value.description) == (
            "unsupportedSort",
            "hardLimit",
        )

    run(server, scenario)


def test_a_part_of_the_results(server: FakeQuotaServer) -> None:
    storage, messages, domain = three_quotas(server)

    async def scenario(session: JMAPSession) -> None:
        by_name = [Quota.name]
        response = await session.execute(
            Quota.query(sort=by_name, position=1, limit=1, calculate_total=True)
            .then(Quota.query(sort=by_name, position=-1))
            .then(Quota.query(sort=by_name, anchor=storage, anchor_offset=1))
            .then(Quota.query(sort=by_name, anchor=storage, anchor_offset=-5))
        )
        window, last, after, before = response.expect_all()
        assert (window.ids, window.position, window.total) == ([storage], 1, 3)
        assert last.ids == [domain]
        assert after.ids == [domain]
        assert before.ids == [messages, storage, domain]

        response = await session.execute(Quota.query(sort=by_name, anchor="gone"))
        with pytest.raises(JMAPYMethodError) as error:
            _ = response.expect_first()
        assert error.value.type == "anchorNotFound"

    run(server, scenario)


def test_a_filter_by_a_property_the_rfc_has_none_for_is_refused(
    server: FakeQuotaServer,
) -> None:
    # `Quota.types == "Email"` would be a condition "types": the RFC's is "type",
    # which Quota.has_type sends. Stalwart 1.3 answers the same, with the name.
    _ = three_quotas(server)

    async def scenario(session: JMAPSession) -> None:
        response = await session.execute(Quota.query(filter=Quota.types == "Email"))
        with pytest.raises(JMAPYMethodError) as error:
            _ = response.expect_first()
        assert (error.value.type, error.value.description) == (
            "unsupportedFilter",
            "types",
        )

    run(server, scenario)


def test_another_account_is_not_found(server: FakeQuotaServer) -> None:
    async def scenario(session: JMAPSession) -> None:
        response = await session.execute(Quota.get(account_id="someone-else"))
        with pytest.raises(JMAPYMethodError) as error:
            _ = response.expect_first()
        assert error.value.type == "accountNotFound"

    run(server, scenario)


def test_follow_the_usage_as_the_rfc_shows(server: FakeQuotaServer) -> None:
    # RFC 9425, section 5.2: ask what changed, and fetch of it only what did
    storage, messages, _ = three_quotas(server)

    async def scenario(session: JMAPSession) -> None:
        response = await session.execute(Quota.get([]))
        state = response.expect_first().state

        # Mail arrives: both of the account's quotas count it
        server.use(storage, 4 * GB + 2_000_000)
        server.use(messages, 1057)

        response = await session.execute(
            Quota.changes(state, max_changes=20).then(
                lambda changed: Quota.get(
                    changed.updated,
                    properties=changed.updated_properties,
                )
            )
        )
        changes, updated = response.expect_all()
        assert (changes.created, changes.destroyed) == ([], [])
        assert changes.updated == [storage, messages]
        assert changes.updated_properties == ["used"]
        assert not changes.has_more_changes
        assert {quota.id: quota.used for quota in updated.list} == {
            storage: 4 * GB + 2_000_000,
            messages: 1057,
        }
        # The server gave the usage and nothing more
        assert all(quota.value_of(Quota.name) is None for quota in updated.list)
        assert updated.state == changes.new_state
        # It was the server that gave the Quota/get its ids and its properties
        (_, get) = server.calls("Quota/get")
        assert get["#ids"]["path"] == "/updated"
        assert get["#properties"]["path"] == "/updatedProperties"

        # Nothing since
        response = await session.execute(Quota.changes(changes.new_state))
        nothing = response.expect_first()
        assert (nothing.created, nothing.updated, nothing.destroyed) == ([], [], [])
        assert nothing.new_state == changes.new_state
        assert nothing.updated_properties is None

    run(server, scenario)


def test_a_change_of_more_than_the_usage_gives_every_property(
    server: FakeQuotaServer,
) -> None:
    # updatedProperties is null unless only `used` changed (RFC 9425, 4.3), and a
    # Quota/get with null `properties` gives them all
    storage, messages, _ = three_quotas(server)

    async def scenario(session: JMAPSession) -> None:
        response = await session.execute(Quota.get([]))
        state = response.expect_first().state

        server.use(storage, 5 * GB)
        server.change(messages, hardLimit=5000, softLimit=None)
        lifted = server.add_quota("Lifted again", hard_limit=1)
        server.remove_quota(lifted)
        added = server.add_quota("Drafts", resource_type="count", hard_limit=100)
        server.remove_quota(storage)

        response = await session.execute(
            Quota.changes(state).then(
                lambda changed: Quota.get(
                    changed.updated,
                    properties=changed.updated_properties,
                )
            )
        )
        changes, updated = response.expect_all()
        assert changes.created == [added]
        assert changes.updated == [messages]
        assert changes.destroyed == [storage]
        assert changes.updated_properties is None
        (quota,) = updated.list
        assert (quota.name, quota.hard_limit, quota.soft_limit) == (
            "Messages",
            5000,
            None,
        )

    run(server, scenario)


def test_changes_come_a_few_at_a_time(server: FakeQuotaServer) -> None:
    # With maxChanges, the server stops at a state in between and says there are
    # more (RFC 8620, section 5.2)
    storage, messages, domain = three_quotas(server)

    async def scenario(session: JMAPSession) -> None:
        response = await session.execute(Quota.get([]))
        state = response.expect_first().state
        server.use(storage, 5 * GB)
        server.use(messages, 1100)
        server.use(storage, 6 * GB)
        server.change(domain, hardLimit=600 * GB)

        seen: list[tuple[list[str], list[str] | None, bool]] = []
        more = True
        while more:
            response = await session.execute(Quota.changes(state, max_changes=2))
            changes = response.expect_first()
            seen.append(
                (changes.updated, changes.updated_properties, changes.has_more_changes)
            )
            state, more = changes.new_state, changes.has_more_changes
        assert seen == [
            ([storage, messages], ["used"], True),
            ([domain], None, False),
        ]

    run(server, scenario)


def test_changes_to_quotas_the_session_is_not_given_are_not_heard(
    server: FakeQuotaServer,
) -> None:
    contacts = server.add_quota("Contacts", hard_limit=GB, types=["ContactCard"])

    async def scenario(session: JMAPSession) -> None:
        response = await session.execute(Quota.get([]))
        state = response.expect_first().state
        server.use(contacts, 5000)
        response = await session.execute(Quota.changes(state))
        assert response.expect_first().updated == []

    run(server, scenario)


def test_how_the_results_of_a_query_changed(server: FakeQuotaServer) -> None:
    # Quota/queryChanges (RFC 9425, section 4.5): what to take out of the results
    # a client holds, and what to put in where
    storage, messages, domain = three_quotas(server)
    fullest_first = [Comparator("used", is_ascending=False)]

    async def scenario(session: JMAPSession) -> None:
        response = await session.execute(
            Quota.query(sort=fullest_first, calculate_total=True)
        )
        query = response.expect_first()
        assert query.ids == [domain, storage, messages]
        assert query.can_calculate_changes

        # The account's storage overtakes the domain's, and a quota is lifted
        server.use(storage, 200 * GB)
        server.remove_quota(messages)
        added = server.add_quota("Drafts", hard_limit=GB, used=150 * GB)

        response = await session.execute(
            Quota.query_changes(
                query.query_state,
                sort=fullest_first,
                calculate_total=True,
            )
        )
        changes = response.expect_first()
        assert changes.old_query_state == query.query_state
        assert changes.removed == [storage, messages]
        assert [(item.id, item.index) for item in changes.added] == [
            (storage, 0),
            (added, 1),
        ]
        assert changes.total == 3

        # More changes than the client will take are refused, to query anew
        response = await session.execute(
            Quota.query_changes(query.query_state, sort=fullest_first, max_changes=3)
        )
        with pytest.raises(JMAPYMethodError) as error:
            _ = response.expect_first()
        assert error.value.type == "tooManyChanges"

        # A filter decides what is in the results at each state
        response = await session.execute(
            Quota.query_changes(
                query.query_state,
                filter=Quota.scope == Scope.DOMAIN,
                up_to_id=domain,
            )
        )
        unchanged = response.expect_first()
        assert (unchanged.removed, unchanged.added) == ([], [])
        assert unchanged.total is None

    run(server, scenario)


def test_a_server_that_cannot_say_what_changed(server: FakeQuotaServer) -> None:
    # As Stalwart 0.16 and 1.3: the state never moves, and both methods of
    # changes are refused, so a client fetches the quotas again
    storage, _, _ = three_quotas(server)
    server.tracks_changes = False

    async def scenario(session: JMAPSession) -> None:
        response = await session.execute(Quota.get([]).then(Quota.query()))
        got, query = response.expect_all()
        assert (got.state, query.query_state) == ("n", "n")
        assert not query.can_calculate_changes

        server.use(storage, 5 * GB)
        response = await session.execute(Quota.changes(got.state))
        with pytest.raises(JMAPYMethodError) as error:
            _ = response.expect_first()
        assert error.value.type == "cannotCalculateChanges"
        response = await session.execute(Quota.query_changes(query.query_state))
        with pytest.raises(JMAPYMethodError) as error:
            _ = response.expect_first()
        assert error.value.type == "cannotCalculateChanges"

        response = await session.execute(Quota.get([storage]))
        again = response.expect_first()
        assert again.state == "n"
        assert again.list[0].used == 5 * GB

    run(server, scenario)


@pytest.mark.parametrize("state", ["99", "not-a-state"])
def test_a_state_the_server_never_had_cannot_be_followed(
    server: FakeQuotaServer,
    state: str,
) -> None:
    _ = three_quotas(server)

    async def scenario(session: JMAPSession) -> None:
        response = await session.execute(Quota.changes(state))
        with pytest.raises(JMAPYMethodError) as error:
            _ = response.expect_first()
        assert error.value.type == "cannotCalculateChanges"

    run(server, scenario)


def test_a_repository_follows_the_quotas_by_push(server: FakeQuotaServer) -> None:
    # session.add_repo(Quota): the server pushes the new state of Quota when a
    # quota changes (RFC 9425, section 6), and the next read asks what changed
    storage, messages, _ = three_quotas(server)

    async def scenario(session: JMAPSession) -> None:
        quotas = await session.add_repo(Quota)
        await pushing(session)
        assert server.event_requests == [
            {"types": "Quota", "closeafter": "no", "ping": "15"},
        ]
        assert [quota.name for quota in await quotas.get_all()] == [
            "alice@example.com",
            "Messages",
            "example.com",
        ]
        assert (await quotas.get(messages)).used == 1056
        assert not quotas.need_sync

        server.use(messages, 1057)
        server.remove_quota(storage)
        await eventually(lambda: quotas.need_sync)
        assert (await quotas.get(messages)).used == 1057
        assert {quota.name for quota in await quotas.get_all()} == {
            "Messages",
            "example.com",
        }
        # Only what changed was fetched, by Quota/changes
        assert len(server.calls("Quota/changes")) == 1
        # Its requests name the session's capabilities like any other
        assert all(
            request["using"] == [CORE_URN, MAIL_URN, URN]
            for request in server.api_requests
        )

    run(server, scenario)


def test_a_repository_on_a_server_that_neither_pushes_nor_tracks_changes(
    server: FakeQuotaServer,
) -> None:
    # As Stalwart 0.16 and 1.3 are for Quota: the event source connects, but no
    # change of a quota is pushed, so nothing tells the repository to look
    # again, and Quota/changes can't say what changed when it does
    storage, messages, _ = three_quotas(server)
    server.tracks_changes = False
    server.pushes = False

    async def scenario(session: JMAPSession) -> None:
        quotas = await session.add_repo(Quota)
        await pushing(session)
        assert (await quotas.get(messages)).used == 1056

        server.use(messages, 1057)
        server.remove_quota(storage)
        # The repository answers from the copy it has
        assert (await quotas.get(messages)).used == 1056
        assert len(await quotas.get_all()) == 3

        # Until it is told to catch up, which loads every quota again
        await quotas.refresh()
        assert (await quotas.get(messages)).used == 1057
        assert {quota.name for quota in await quotas.get_all()} == {
            "Messages",
            "example.com",
        }

    run(server, scenario)
