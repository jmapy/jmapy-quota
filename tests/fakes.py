# Copyright (c) 2026 Nathan Zilora
# SPDX-License-Identifier: MIT

"""
A fake JMAP server with the JMAP Quotas capability, for the scenario tests.

`FakeQuotaServer` keeps one account's quotas in memory. `serve` runs it on
127.0.0.1, so jmapy's own session and request code sends it the requests this
library builds, as it would to a real server. It answers the four methods of RFC
9425, Quota/get, /changes, /query and /queryChanges, and result references
between calls. Like a real server it wants basic auth on every endpoint, refuses
a method whose capability the request doesn't name in `using`, and refuses
arguments, properties, filters and sorts it doesn't know, so a misspelt property
name fails a test.

Quotas are the server's to make: there is no Quota/set. A test stages what an
administrator does with `add_quota`, `change` and `remove_quota`, and what the
account's own use does with `use`.

It applies RFC 9425's rule about `using` (section 4.1) as Stalwart 1.3 does: a
quota's `types` has only the types of the capabilities the request names, and a
quota with none left isn't there at all. The server has the mail and contacts
capabilities besides, for requests to name or leave out. Stalwart 0.16 skips
the rule, and gives every type whatever the request names.

It follows the RFC where Stalwart 0.16 and 1.3 (seen 2026-12-16) do less:

- It tracks changes. The state counts up, Quota/changes answers from a log, with
  `updatedProperties`, and Quota/queryChanges from the results at the old state.
  Stalwart's state is "n" for ever, and it answers both methods with
  cannotCalculateChanges: `tracks_changes = False` has the fake do the same.
- It pushes the new state of Quota over its event source at each change, as
  section 6 requires, which is how a jmapy repository hears of one. Stalwart
  pushes nothing for Quota: `pushes = False` has the fake do the same.
- It refuses a name in /get's `properties` that isn't a property, with
  invalidArguments. Stalwart ignores it.
- It filters and sorts a query. Stalwart 1.3 does; 0.16 ignores `filter`, `sort`
  and the window, and answers every quota each time.

Where the RFC leaves a choice it does as Stalwart 1.3 does: an account has no
quota until one is set for it; a quota has every property, with `warnLimit`,
`softLimit` and `description` null when unset; a `type` filter is compared with
the types the `using` rule left; and unsupportedFilter and unsupportedSort name
what wasn't known in their description.
"""

import asyncio
import itertools
import json
from collections.abc import AsyncGenerator, Callable, Coroutine, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Literal, cast

from aiohttp import encode_basic_auth, web
from aiohttp.test_utils import TestServer
from jmapy.auth import BasicLogin
from jmapy.capability.base import CapabilityType
from jmapy.capability.mail import MailCapability
from jmapy.session import JMAPSession, start_session

from jmapy.capability.quota import QuotaCapability

type JSON = dict[str, Any]
type Method = Callable[[JSON, set[str]], JSON]
"""A method: its arguments and the request's `using` in, its response out."""

ACCOUNT = "a1"
EMAIL = "alice@example.com"
PASSWORD = "hunter2"  # noqa: S105
CORE_URN = "urn:ietf:params:jmap:core"
MAIL_URN = "urn:ietf:params:jmap:mail"
CONTACTS_URN = "urn:ietf:params:jmap:contacts"
URN = "urn:ietf:params:jmap:quota"

CORE_SETTINGS: JSON = {
    "maxSizeUpload": 50_000_000,
    "maxConcurrentUpload": 4,
    "maxSizeRequest": 10_000_000,
    "maxConcurrentRequests": 4,
    "maxCallsInRequest": 16,
    "maxObjectsInGet": 500,
    "maxObjectsInSet": 500,
    "collationAlgorithms": ["i;ascii-casemap"],
}

SESSION_SETTINGS: JSON = {}
"""The capability's object in the session's capabilities: empty (RFC 9425, 2.1)."""

ACCOUNT_SETTINGS: JSON = {}
"""The capability's object in the account's accountCapabilities: empty (2.1)."""

MAIL_ACCOUNT_SETTINGS: JSON = {
    "maxMailboxesPerEmail": None,
    "maxMailboxDepth": 10,
    "maxSizeMailboxName": 255,
    "maxSizeAttachmentsPerEmail": 50_000_000,
    "emailQuerySortOptions": ["receivedAt", "size", "subject"],
    "mayCreateTopLevelMailbox": True,
}

CONTACTS_ACCOUNT_SETTINGS: JSON = {
    "maxAddressBooksPerCard": None,
    "mayCreateAddressBook": True,
}

CAPABILITIES: JSON = {
    CORE_URN: CORE_SETTINGS,
    MAIL_URN: {},
    CONTACTS_URN: {},
    URN: SESSION_SETTINGS,
}
"""The server's capabilities, with the value of each in the session resource."""

ACCOUNT_CAPABILITIES: JSON = {
    CORE_URN: {},
    MAIL_URN: MAIL_ACCOUNT_SETTINGS,
    CONTACTS_URN: CONTACTS_ACCOUNT_SETTINGS,
    URN: ACCOUNT_SETTINGS,
}

TYPE_CAPABILITIES: dict[str, str] = {
    "Mailbox": MAIL_URN,
    "Thread": MAIL_URN,
    "Email": MAIL_URN,
    "AddressBook": CONTACTS_URN,
    "ContactCard": CONTACTS_URN,
}
"""The capability of each data type a quota here may count (IANA's registry)."""

QUOTA_PROPERTIES = frozenset(
    {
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
    },
)
"""The properties of a Quota (RFC 9425, section 4.1)."""

SCOPES = frozenset({"account", "domain", "global"})
"""The values of a Quota's scope (RFC 9425, section 3.1)."""

RESOURCE_TYPES = frozenset({"count", "octets"})
"""The values of a Quota's resourceType (RFC 9425, section 3.2)."""

SORTS = frozenset({"name", "used"})
"""The properties a Quota/query sorts by (RFC 9425, section 4.4)."""


class MethodError(Exception):
    """A method call's error response (RFC 8620, section 3.6.2)."""

    def __init__(self, kind: str, description: str | None = None) -> None:
        super().__init__(kind)
        self.kind: str = kind
        self.description: str | None = description

    def response(self) -> JSON:
        answer: JSON = {"type": self.kind}
        if self.description is not None:
            answer["description"] = self.description
        return answer


@dataclass
class Change:
    """One change to a quota, logged for Quota/changes."""

    state: int
    kind: Literal["created", "updated", "destroyed"]
    id: str
    types: list[str]
    """The quota's types then: a request hears of it that names one's capability."""
    only_used: bool = False
    """Whether nothing but `used` changed (RFC 9425, section 4.3)."""


@dataclass
class _Stream:
    """An open event stream: the types it pushes (all if None), and what to send."""

    types: set[str] | None
    close_after_state: bool
    queue: asyncio.Queue[str | None] = field(default_factory=asyncio.Queue)


class FakeQuotaServer:
    """An in-memory JMAP server with the capability, for one account: EMAIL's."""

    def __init__(self) -> None:
        # An account has no quota until an administrator sets one, as on Stalwart
        self.quotas: dict[str, JSON] = {}
        self.state: int = 0
        self.log: list[Change] = []
        self.history: dict[int, dict[str, JSON]] = {0: {}}
        """The quotas at each state, which Quota/queryChanges compares."""
        self.tracks_changes: bool = True
        """
        Whether the server can say what changed. Without, it answers as Stalwart
        does: the state is "n" for ever, and Quota/changes and Quota/queryChanges
        are cannotCalculateChanges.
        """
        self.pushes: bool = True
        """
        Whether the server pushes the new state of Quota over its event streams
        when a quota changes (RFC 9425, section 6). Stalwart doesn't.
        """
        self.api_requests: list[JSON] = []
        """Every API request body, as the server got it."""
        self.event_requests: list[dict[str, str]] = []
        """The query of every request for the event source."""
        self._ids: itertools.count[int] = itertools.count(1)
        self._streams: list[_Stream] = []

    # What happens on the server by itself, for tests to stage.

    def add_quota(
        self,
        name: str,
        *,
        hard_limit: int,
        used: int = 0,
        resource_type: str = "octets",
        scope: str = "account",
        types: Sequence[str] = ("Email",),
        warn_limit: int | None = None,
        soft_limit: int | None = None,
        description: str | None = None,
    ) -> str:
        """Set a quota for the account, as an administrator does; return its id."""
        quota_id = f"Q{next(self._ids)}"
        self.quotas[quota_id] = {
            "id": quota_id,
            "resourceType": resource_type,
            "used": used,
            "warnLimit": warn_limit,
            "softLimit": soft_limit,
            "hardLimit": hard_limit,
            "scope": scope,
            "name": name,
            "description": description,
            "types": list(types),
        }
        self._changed("created", quota_id)
        return quota_id

    def use(self, quota_id: str, used: int) -> None:
        """Have the usage a quota counts become `used`, as storing mail does."""
        self.quotas[quota_id]["used"] = used
        self._changed("updated", quota_id, only_used=True)

    def change(self, quota_id: str, **properties: object) -> None:
        """Set properties of a quota by their JMAP names, as an administrator does."""
        self.quotas[quota_id].update(properties)
        self._changed("updated", quota_id)

    def remove_quota(self, quota_id: str) -> None:
        """Lift a quota from the account."""
        self._changed("destroyed", quota_id)
        del self.quotas[quota_id]

    def calls(self, method: str) -> list[JSON]:
        """Return the arguments of every call of `method` the server got."""
        return [
            args
            for request in self.api_requests
            for name, args, _ in cast(
                "list[tuple[str, JSON, str]]",
                request["methodCalls"],
            )
            if name == method
        ]

    def hang_up(self) -> None:
        """End every open event stream."""
        for stream in self._streams:
            stream.queue.put_nowait(None)

    def _changed(
        self,
        kind: Literal["created", "updated", "destroyed"],
        quota_id: str,
        *,
        only_used: bool = False,
    ) -> None:
        self.state += 1
        types = cast("list[str]", self.quotas[quota_id]["types"])
        self.log.append(Change(self.state, kind, quota_id, types, only_used))
        self.history[self.state] = {
            key: dict(quota)
            for key, quota in self.quotas.items()
            if not (kind == "destroyed" and key == quota_id)
        }
        if not self.pushes:
            return
        # The state of the type in the account, to those listening for it (RFC
        # 8620, section 7.1)
        change = {
            "@type": "StateChange",
            "changed": {ACCOUNT: {"Quota": self._state()}},
        }
        for stream in self._streams:
            if stream.types is None or "Quota" in stream.types:
                stream.queue.put_nowait(json.dumps(change))

    def _state(self) -> str:
        return str(self.state) if self.tracks_changes else "n"

    def _since(self, state: object) -> int:
        """Read a state the client gives, if the changes since it can be told."""
        if (
            not self.tracks_changes
            or not isinstance(state, str)
            or not state.isdecimal()
            or int(state) not in self.history
        ):
            raise MethodError(kind="cannotCalculateChanges")
        return int(state)

    def app(self) -> web.Application:
        app = web.Application(middlewares=[self._auth])
        _ = app.router.add_get("/.well-known/jmap", self._session)
        _ = app.router.add_post("/api", self._api)
        _ = app.router.add_get("/events", self._events)
        return app

    @web.middleware
    async def _auth(
        self,
        request: web.Request,
        handler: Callable[[web.Request], Any],
    ) -> web.StreamResponse:
        if request.headers.get("Authorization") != encode_basic_auth(EMAIL, PASSWORD):
            return web.Response(status=401)
        return cast("web.StreamResponse", await handler(request))

    async def _session(self, request: web.Request) -> web.Response:
        base = str(request.url.origin())
        return web.json_response(
            {
                "capabilities": CAPABILITIES,
                "accounts": {
                    ACCOUNT: {
                        "name": EMAIL,
                        "isPersonal": True,
                        "isReadOnly": False,
                        "accountCapabilities": ACCOUNT_CAPABILITIES,
                    },
                },
                "primaryAccounts": dict.fromkeys(CAPABILITIES, ACCOUNT),
                "username": EMAIL,
                "apiUrl": f"{base}/api",
                "downloadUrl": (
                    f"{base}/download/{{accountId}}/{{blobId}}/{{name}}?accept={{type}}"
                ),
                "uploadUrl": f"{base}/upload/{{accountId}}/",
                "eventSourceUrl": (
                    f"{base}/events?types={{types}}&closeafter={{closeafter}}"
                    "&ping={ping}"
                ),
                "state": "s1",
            },
        )

    async def _api(self, request: web.Request) -> web.Response:
        body = cast("JSON", await request.json())
        self.api_requests.append(body)
        using = set(cast("list[str]", body["using"]))
        if unknown := using - set(CAPABILITIES):
            # The whole request is refused (RFC 8620, section 3.6.1)
            return web.json_response(
                {
                    "type": "urn:ietf:params:jmap:error:unknownCapability",
                    "status": 400,
                    "detail": f"Unknown capabilities: {', '.join(sorted(unknown))}",
                },
                status=400,
                content_type="application/problem+json",
            )
        responses: list[list[object]] = []
        for name, args, call_id in cast(
            "list[tuple[str, JSON, str]]",
            body["methodCalls"],
        ):
            try:
                answer = (name, self._call(name, args, responses, using))
            except MethodError as error:
                answer = ("error", error.response())
            responses.append([*answer, call_id])
        return web.json_response({"methodResponses": responses, "sessionState": "s1"})

    def _call(
        self,
        name: str,
        args: JSON,
        responses: list[list[object]],
        using: set[str],
    ) -> JSON:
        # RFC 9425 has these four and no others: no Quota/set, no Quota/copy
        methods: dict[str, tuple[str, Method]] = {
            "Quota/get": (URN, self._get),
            "Quota/changes": (URN, self._changes),
            "Quota/query": (URN, self._query),
            "Quota/queryChanges": (URN, self._query_changes),
        }
        resolved = _resolve(args, responses)
        capability, method = methods.get(name, (None, None))
        # Without the method's capability in `using`, the server acts as if it had
        # no such method (RFC 8620, section 1.8)
        if method is None or capability not in using:
            raise MethodError(kind="unknownMethod")
        if resolved.get("accountId") != ACCOUNT:
            raise MethodError(kind="accountNotFound")
        return {"accountId": ACCOUNT, **method(resolved, using)}

    def _get(self, args: JSON, using: set[str]) -> JSON:
        """Answer Quota/get: the standard /get (RFC 9425, section 4.2)."""
        _only(args, {"ids", "properties"})
        found = _visible(self.quotas, using)
        ids = cast("list[str] | None", args.get("ids"))
        properties = cast("list[str] | None", args.get("properties"))
        if properties is not None and (unknown := set(properties) - QUOTA_PROPERTIES):
            raise MethodError(
                kind="invalidArguments",
                description=f"Unknown properties: {sorted(unknown)}",
            )
        picked = [found[i] for i in (found if ids is None else ids) if i in found]
        return {
            "state": self._state(),
            "list": [
                quota
                if properties is None
                else {k: v for k, v in quota.items() if k in {*properties, "id"}}  # pyright: ignore[reportAny]
                for quota in picked
            ],
            "notFound": [i for i in ids or [] if i not in found],
        }

    def _changes(self, args: JSON, using: set[str]) -> JSON:
        """Answer Quota/changes from the log (RFC 8620, 5.2; RFC 9425, 4.3)."""
        _only(args, {"sinceState", "maxChanges"})
        since = self._since(args.get("sinceState"))
        max_changes = cast("object", args.get("maxChanges"))
        if max_changes is not None and (
            not isinstance(max_changes, int) or max_changes < 1
        ):
            raise MethodError(kind="invalidArguments", description="maxChanges")
        heard = [
            change
            for change in self.log
            if change.state > since and _counted(change.types, using)
        ]
        # No more ids than maxChanges: the rest are for the next call, which
        # goes on from the state of the last change given
        kept: list[Change] = []
        for change in heard:
            ids = {c.id for c in kept}
            if change.id not in ids and len(ids) == max_changes:
                break
            kept.append(change)
        more = len(kept) < len(heard)
        created = {c.id for c in kept if c.kind == "created"}
        destroyed = {c.id for c in kept if c.kind == "destroyed"}
        # Made and gone again since: nothing the client needs to hear of
        gone = created & destroyed
        updated = {c.id for c in kept if c.kind == "updated"} - created - destroyed
        return {
            "oldState": str(since),
            "newState": str(kept[-1].state) if more else self._state(),
            "hasMoreChanges": more,
            "created": sorted(created - gone),
            "updated": sorted(updated),
            "destroyed": sorted(destroyed - gone),
            # ["used"] when nothing else changed, and null when the server can't
            # say so (RFC 9425, section 4.3)
            "updatedProperties": ["used"]
            if kept and all(c.only_used for c in kept)
            else None,
        }

    def _query(self, args: JSON, using: set[str]) -> JSON:
        """Answer Quota/query: the standard /query (RFC 9425, section 4.4)."""
        _only(
            args,
            {
                "filter",
                "sort",
                "position",
                "anchor",
                "anchorOffset",
                "limit",
                "calculateTotal",
            },
        )
        ids = _results(_visible(self.quotas, using), args)
        position = cast("int", args.get("position", 0))
        if (anchor := cast("str | None", args.get("anchor"))) is not None:
            if anchor not in ids:
                raise MethodError(kind="anchorNotFound")
            position = ids.index(anchor) + cast("int", args.get("anchorOffset", 0))
        elif position < 0:
            # From the end of the results (RFC 8620, section 5.5)
            position += len(ids)
        position = max(position, 0)
        limit = cast("int | None", args.get("limit"))
        answer: JSON = {
            "queryState": self._state(),
            "canCalculateChanges": self.tracks_changes,
            "position": position,
            "ids": ids[position:] if limit is None else ids[position:][:limit],
        }
        if args.get("calculateTotal"):
            answer["total"] = len(ids)
        return answer

    def _query_changes(self, args: JSON, using: set[str]) -> JSON:
        """Answer Quota/queryChanges: the standard one (RFC 9425, section 4.5)."""
        _only(
            args,
            {
                "filter",
                "sort",
                "sinceQueryState",
                "maxChanges",
                "upToId",
                "calculateTotal",
            },
        )
        since = self._since(args.get("sinceQueryState"))
        old = _visible(self.history[since], using)
        new = _visible(self.quotas, using)
        old_ids, new_ids = _results(old, args), _results(new, args)
        # Any property may have changed, and the sort is by ones that do, so a
        # quota that changed at all is taken out of the old results and put in
        # the new ones where it now belongs (RFC 8620, section 5.6). Nothing is
        # immutable, so upToId lets nothing be left out.
        changed = {i for i in old.keys() | new.keys() if old.get(i) != new.get(i)}
        removed = [i for i in old_ids if i in changed]
        added = [
            {"id": quota_id, "index": index}
            for index, quota_id in enumerate(new_ids)
            if quota_id in changed
        ]
        max_changes = cast("int | None", args.get("maxChanges"))
        if max_changes is not None and len(removed) + len(added) > max_changes:
            raise MethodError(kind="tooManyChanges")
        answer: JSON = {
            "oldQueryState": str(since),
            "newQueryState": self._state(),
            "removed": removed,
            "added": added,
        }
        if args.get("calculateTotal"):
            answer["total"] = len(new_ids)
        return answer

    async def _events(self, request: web.Request) -> web.StreamResponse:
        """Serve the event source, which pushes each change (RFC 8620, 7.3)."""
        self.event_requests.append(dict(request.query))
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        _ = await response.prepare(request)
        types = request.query["types"]
        stream = _Stream(
            None if types == "*" else set(types.split(",")),
            close_after_state=request.query["closeafter"] == "state",
        )
        self._streams.append(stream)
        try:
            await _send_events(response, stream, float(request.query["ping"]))
        except ConnectionResetError:
            pass
        finally:
            self._streams.remove(stream)
        return response


async def _send_events(
    response: web.StreamResponse,
    stream: _Stream,
    interval: float,
) -> None:
    """Send `stream`'s changes, and a ping after `interval` s of none, until ended."""
    while True:
        try:
            async with asyncio.timeout(interval or None):
                change = await stream.queue.get()
        except TimeoutError:
            ping = json.dumps({"interval": interval})
            await response.write(f"event: ping\ndata: {ping}\n\n".encode())
            continue
        if change is None:
            return
        await response.write(f"event: state\ndata: {change}\n\n".encode())
        if stream.close_after_state:
            return


@asynccontextmanager
async def serve(server: FakeQuotaServer) -> AsyncGenerator[str]:
    """Run `server` on 127.0.0.1 and give the URL of its session resource."""
    async with TestServer(server.app(), host="127.0.0.1") as http:
        try:
            yield str(http.make_url("/.well-known/jmap"))
        finally:
            server.hang_up()


@asynccontextmanager
async def connected(
    server: FakeQuotaServer,
    *capabilities: type[CapabilityType[JMAPSession, Any, Any]],
) -> AsyncGenerator[JMAPSession]:
    """
    Start a session on `server`, as an application would.

    With the quota and mail capabilities, unless `capabilities` are given.
    """
    async with (
        serve(server) as endpoint,
        start_session(
            BasicLogin(EMAIL, PASSWORD),
            *(capabilities or (QuotaCapability, MailCapability)),
            jmap_session_endpoint=endpoint,
        ) as session,
    ):
        yield session


def run(
    server: FakeQuotaServer,
    scenario: Callable[[JMAPSession], Coroutine[Any, Any, None]],
    *capabilities: type[CapabilityType[JMAPSession, Any, Any]],
) -> None:
    """Run `scenario` in a session on `server`, served for the while."""

    async def main() -> None:
        async with connected(server, *capabilities) as session:
            await scenario(session)

    asyncio.run(main())


async def eventually(condition: Callable[[], bool]) -> None:
    """Wait up to 5 seconds for `condition`, which jmapy's tasks make true."""
    async with asyncio.timeout(5):
        while not condition():  # noqa: ASYNC110  # jmapy's state has no event to wait on
            await asyncio.sleep(0.01)


async def pushing(session: JMAPSession) -> None:
    """
    Wait until the server can push changes to `session`.

    A repository connects to the event source when the session gets it. Await
    this before staging a change the repository should hear of by a push.
    """
    await eventually(lambda: session.core.push_connected)


# What the methods above answer with.


def _only(args: JSON, known: set[str]) -> None:
    """Refuse an argument the method doesn't have (RFC 8620, section 3.6.2)."""
    if unknown := set(args) - known - {"accountId"}:
        raise MethodError(
            kind="invalidArguments",
            description=f"Unknown arguments: {sorted(unknown)}",
        )


def _counted(types: list[str], using: set[str]) -> list[str]:
    """Return those of `types` whose capability a request that names `using` uses."""
    return [name for name in types if TYPE_CAPABILITIES.get(name) in using]


def _visible(quotas: dict[str, JSON], using: set[str]) -> dict[str, JSON]:
    """
    Return the quotas a request that names `using` is given, by id.

    Each has only the types of the capabilities the request names, and one with
    none of those isn't given at all (RFC 9425, section 4.1).
    """
    return {
        quota_id: {**quota, "types": types}
        for quota_id, quota in quotas.items()
        if (types := _counted(cast("list[str]", quota["types"]), using))
    }


def _check_filter(query: JSON) -> None:
    """Refuse a filter with a condition or a value RFC 9425 doesn't have (4.4)."""
    if "operator" in query:
        for condition in cast("list[JSON]", query["conditions"]):
            _check_filter(condition)
        return
    values = {"scope": SCOPES, "resourceType": RESOURCE_TYPES}
    for name, value in query.items():  # pyright: ignore[reportAny]
        if name not in {"name", "scope", "resourceType", "type"}:
            raise MethodError(kind="unsupportedFilter", description=name)
        if not isinstance(value, str) or value not in values.get(name, {value}):
            raise MethodError(kind="invalidArguments", description=name)


def _matches(quota: JSON, query: JSON) -> bool:
    """Whether a filter, a FilterCondition or a FilterOperator, matches `quota`."""
    if "operator" in query:
        results = [_matches(quota, c) for c in cast("list[JSON]", query["conditions"])]
        match cast("str", query["operator"]):
            case "AND":
                return all(results)
            case "OR":
                return any(results)
            case _:
                return not any(results)
    # Every condition given must match: "name" a part of the name, "type" one of
    # the types, and the others the whole value (RFC 9425, section 4.4)
    return all(
        value in quota["name"]
        if name == "name"
        else value in quota["types"]
        if name == "type"
        else quota[name] == value
        for name, value in query.items()  # pyright: ignore[reportAny]
    )


def _results(quotas: dict[str, JSON], args: JSON) -> list[str]:
    """Return the ids of `quotas` that a query's filter matches, in its sort order."""
    query = cast("JSON | None", args.get("filter"))
    comparators = cast("list[JSON]", args.get("sort") or [])
    if query is not None:
        _check_filter(query)
    for comparator in comparators:
        if unknown := set(comparator) - {"property", "isAscending", "collation"}:
            raise MethodError(
                kind="invalidArguments",
                description=f"Unknown in a Comparator: {sorted(unknown)}",
            )
        if comparator["property"] not in SORTS:
            raise MethodError(
                kind="unsupportedSort",
                description=cast("str", comparator["property"]),
            )
    # By id where the comparators don't decide, so that the order is the same
    # each time (RFC 8620, section 5.5)
    found = sorted(
        (q for q in quotas.values() if query is None or _matches(q, query)),
        key=lambda quota: cast("str", quota["id"]),
    )
    # By each comparator in turn, the first deciding
    for comparator in reversed(comparators):
        found.sort(
            key=_by(cast("str", comparator["property"])),
            reverse=not comparator.get("isAscending", True),
        )
    return [cast("str", quota["id"]) for quota in found]


def _by(prop: str) -> Callable[[JSON], str | int]:
    """Give the sort key that is a quota's `prop`: its name or its usage."""
    return lambda quota: cast("str | int", quota[prop])


def _resolve(args: JSON, responses: list[list[object]]) -> JSON:
    """Replace result references ("#ids": {"resultOf": ...}) with their values."""
    resolved: JSON = {}
    for key, value in args.items():  # pyright: ignore[reportAny]
        if not key.startswith("#"):
            resolved[key] = value
            continue
        reference = cast("dict[str, str]", value)
        result = next(
            (
                response
                for name, response, call_id in responses
                if call_id == reference["resultOf"] and name == reference["name"]
            ),
            None,
        )
        if result is None:
            raise MethodError(kind="invalidResultReference")
        resolved[key[1:]] = _pointer(result, reference["path"].split("/")[1:])
    return resolved


def _pointer(value: object, parts: list[str]) -> object:
    """Evaluate a JSON pointer, where * maps over a list (RFC 8620, 3.7)."""
    if not parts:
        return value
    head, *rest = parts
    head = head.replace("~1", "/").replace("~0", "~")
    if head == "*":
        items = [_pointer(item, rest) for item in cast("list[object]", value)]
        # A list from each item is flattened into one
        return [
            leaf
            for item in items
            for leaf in (
                cast("list[object]", item) if isinstance(item, list) else [item]
            )
        ]
    if isinstance(value, list):
        return _pointer(cast("list[object]", value)[int(head)], rest)
    return _pointer(cast("dict[str, object]", value)[head], rest)
