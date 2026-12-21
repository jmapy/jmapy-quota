Using it with jmapy
===================

jmapy-quota adds only its own data type. The rest is jmapy's: logins,
sessions, method chains and result references, paging and push. If you are new
to jmapy, its `quickstart <https://jmapy.github.io/jmapy/guide/quickstart.html>`_
explains those. This page covers what jmapy-quota adds.

Starting a session
------------------

Pass `.QuotaCapability` to ``start_session``, along with the capabilities whose
quotas you want: here jmapy-mail's ``MailCapability``, for the quotas that count
mail. `Which quotas a session is given`_ says why that matters. A request about
quotas then names the capabilities in its ``using`` by itself.

.. code-block:: python

   import asyncio

   from jmapy.auth import BasicLogin
   from jmapy.capability.mail import MailCapability
   from jmapy.session import start_session

   from jmapy.capability.quota import Quota, QuotaCapability


   async def main() -> None:
       login = BasicLogin("me@example.com", "secret")
       async with start_session(
           login,
           QuotaCapability,
           MailCapability
       ) as session:
           response = await session.execute(
               Quota.get()
           )
           for quota in response.expect_first().list:
               print(quota.name, quota.used, quota.hard_limit)


   asyncio.run(main())

The capability has no settings: RFC 9425 (section 2.1) makes both of its
objects in the session resource empty. ``session.supports(QuotaCapability)``
says whether the server has it.

The data type
-------------

The one data type is a class with a class method for each of its JMAP methods:

.. list-table::
   :header-rows: 1

   * - Type
     - Methods
   * - `.Quota`
     - ``get``, ``changes``, ``query``, ``query_changes``

A method returns a method chain, which ``.then`` adds calls to and
``session.execute`` sends, as for any jmapy type. The properties are class
attributes in snake_case, such as ``Quota.hard_limit`` and
``Quota.resource_type``.

There is no ``Quota.set``. RFC 9425 leaves setting quotas to the server's own
administration, so a quota can't be made, changed or destroyed over JMAP. On
Stalwart, an administrator sets an account's ``quotas`` through the management
API, which `jmapy-stalwart <https://jmapy.github.io/jmapy-stalwart/>`_ covers.

Reading a quota
---------------

A `.Quota` is a limit and the usage counted against it:

- ``resource_type`` is the unit of its numbers, a `.ResourceType`: ``OCTETS``
  for a size in bytes, ``COUNT`` for a number of objects.
- ``used`` is how much is used now, which the server works out.
- ``hard_limit`` is the limit. Once it is reached, the server refuses to create
  or update the objects that the quota counts.
- ``soft_limit`` and ``warn_limit`` are lower marks, each None when the quota
  has none. Past the soft limit a server may refuse some operations and allow
  others: sending mail, say, but not receiving it. The warn limit only says
  that the hard limit is near.
- ``types`` are the names of the data types whose objects it counts, such as
  ``"Email"``.
- ``scope`` is whose usage it counts, a `.Scope`: ``ACCOUNT`` for the user's
  own account, ``DOMAIN`` for every account of its domain, ``GLOBAL`` for every
  account of the server. Servers should show the last two to administrators
  only (section 8).
- ``name`` names the quota, and ``description`` describes it for a person to
  read, or is None. A server may write the description in the language the
  session asked for, with ``start_session(..., accept_language="fr")``.

.. code-block:: python

   response = await session.execute(
       Quota.get()
   )
   for quota in response.expect_first().list:
       left = quota.hard_limit - quota.used
       print(f"{quota.name}: {left} {quota.resource_type} left")
       if quota.warn_limit is not None and quota.used >= quota.warn_limit:
           print("  nearly full")

``Quota.get()`` without ids fetches every quota of the account, and with
``properties`` only those properties. Reading one that wasn't fetched raises
``TypeError``, but for the three that may be None, which then read None.

Which quotas a session is given
-------------------------------

A server gives a request only what it takes the client to understand. It
leaves out of ``types`` each data type whose capability the request doesn't
name in its ``using``, and it leaves out a quota none of whose types are left
(section 4.1). jmapy names in ``using`` only the capabilities a request needs,
which for a request about quotas would be this one alone, and such a request
would be given no quota at all.

So `.QuotaCapability` has every request with a ``Quota`` call name each
capability the session was started with, if the server has it. A session
started with ``QuotaCapability`` and ``MailCapability`` is given the quotas
that count ``Email``, ``Mailbox`` or ``Thread`` objects, with those types in
``types``. To see the quotas of contacts or calendars, start the session with a
capability for them too.

Filters and sorting
-------------------

RFC 9425 has four filter conditions for ``Quota.query`` (section 4.4):

- ``Quota.name_contains(text)`` matches the quotas with ``text`` in their name.
- ``Quota.scope == Scope.ACCOUNT`` matches those of that scope.
- ``Quota.resource_type == ResourceType.OCTETS`` matches those in that unit.
- ``Quota.has_type(Email)`` matches those that count that data type. It takes a
  data type or its name, ``"Email"``.

``and_``, ``or_`` and ``not_`` from ``jmapy.orm`` combine them. A query sorts
by ``Quota.name`` or ``Quota.used``, and servers need not sort by anything
else: Stalwart 1.3 answers ``unsupportedSort`` to the rest.

.. code-block:: python

   from jmapy.capability.mail import Email
   from jmapy.orm import and_
   from jmapy.orm.filtering import Comparator

   from jmapy.capability.quota import ResourceType, Scope

   response = await session.execute(
       Quota.query(
           filter=and_(
               Quota.scope == Scope.ACCOUNT,
               Quota.resource_type == ResourceType.OCTETS,
               Quota.has_type(Email)
           ),
           sort=[Comparator("used", is_ascending=False)]
       ).then(
           lambda found: Quota.get(found.ids)
       )
   )
   _, quotas = response.expect_all()

When the server refuses
-----------------------

RFC 9425 adds no errors of its own, and no SetError: there is no ``Quota/set``.
What a quota does shows in the other data types. When a ``set`` would take an
account past a hard limit, the server refuses that object with RFC 8620's
``overQuota``:

.. code-block:: python

   from jmapy.capability.mail import Email

   response = await session.execute(
       Email.set(
           create={"draft": draft}
       )
   )
   refused = response.expect_first().not_created or {}
   if "draft" in refused and refused["draft"].type == "overQuota":
       print("The account is full")

A quota's own methods fail with the errors of the standard methods, which
``expect_first`` and ``expect_all`` raise as ``JMAPYMethodError``:
``unsupportedFilter`` and ``unsupportedSort`` from ``query``, for a filter or a
sort the server doesn't have, and ``cannotCalculateChanges`` from ``changes``
and ``query_changes``.

Keeping up with changes
-----------------------

``Quota.changes(state)`` says which quotas changed since ``state``, the state
that an earlier ``get`` or ``changes`` gave. Usage changes often and limits
seldom, so its response, a `.QuotaChangesResponse`, has one property more than
other types' (section 4.3): ``updated_properties`` is ``["used"]`` when only
the usage of the updated quotas changed, and None when more did or the server
can't tell. Given to ``Quota.get`` in the same request, it fetches no more than
changed:

.. code-block:: python

   response = await session.execute(
       Quota.changes(
           state
       ).then(
           lambda changes: Quota.get(
               changes.updated,
               properties=changes.updated_properties
           )
       )
   )
   changes, updated = response.expect_all()
   for quota in updated.list:
       print(quota.id, quota.used)
   state = changes.new_state

``Quota.query_changes(query_state, filter=..., sort=...)`` does the same for
the results of a query: what to take out of them, and what to put in where.

``session.state_changes(Quota)`` tells you when quotas change, and
``await session.add_repo(Quota)`` keeps a copy of them that a push brings up to
date. jmapy's guide to `push <https://jmapy.github.io/jmapy/guide/push.html>`_
has the details. Both depend on the server pushing the changes of ``Quota``,
which RFC 9425 requires (section 6) and Stalwart doesn't do.

.. _on-stalwart:

On Stalwart
-----------

jmapy-quota was run against Stalwart 0.16.27 and 1.3.0, which differ from the
RFC, and from each other, in these ways:

- **An account has a quota only once an administrator sets one**, and only its
  storage limit, ``maxDiskQuota``, shows as a `.Quota`: in octets, of account
  scope, named for the account's address, with no warn or soft limit and no
  description. Its limits on numbers of objects, such as ``maxEmails``, don't
  show.
- **Stalwart 1.3 applies the rule about** ``using`` and 0.16 doesn't. 1.3 lists
  ``Email`` for the mail capability, and ``ContactCard``, ``CalendarEvent``,
  ``SieveScript`` and ``FileNode`` for theirs. 0.16 lists all five whatever the
  request names.
- **Neither can say what changed.** The state of ``Quota`` is the same for ever,
  and ``Quota.changes`` and ``Quota.query_changes`` answer
  ``cannotCalculateChanges``. Fetch the quotas again instead.
- **Neither pushes the changes of** ``Quota``. ``session.state_changes(Quota)``
  hears nothing, and a repository keeps the usage it first loaded while the
  session's push channel is connected:
  ``await repository.refresh()`` before a read fetches it again.
- **Stalwart 0.16 ignores the arguments of** ``Quota.query``: the filter, the
  sort and the window. It answers the id of the account's quota each time. 1.3
  filters and sorts as the RFC says, and its ``name`` filter tells capitals
  from small letters.
