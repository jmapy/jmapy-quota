Examples
========

Each example runs in a session started as in :doc:`usage`, with these imports:

.. code-block:: python

   from jmapy.capability.mail import Email
   from jmapy.errors import JMAPYMethodError
   from jmapy.orm import and_
   from jmapy.orm.filtering import Comparator

   from jmapy.capability.quota import Quota, ResourceType, Scope

Show how full the account is
----------------------------

.. code-block:: python

   response = await session.execute(
       Quota.get()
   )
   for quota in response.expect_first().list:
       share = quota.used / quota.hard_limit if quota.hard_limit else 1.0
       print(f"{quota.name}: {share:.0%} of {quota.hard_limit} {quota.resource_type}")
       if quota.soft_limit is not None and quota.used >= quota.soft_limit:
           print("  over the soft limit: the server may refuse some operations")
       elif quota.warn_limit is not None and quota.used >= quota.warn_limit:
           print("  nearly full")

Without ids, ``Quota.get`` fetches every quota of the account that counts a
data type the session knows. A quota of ``OCTETS`` and one of ``COUNT`` can't be
added up, so each is shown against its own limit. The soft and warn limits are
None on a quota that has none, as every quota on Stalwart.

Find the room left for mail
---------------------------

.. code-block:: python

   response = await session.execute(
       Quota.query(
           filter=and_(
               Quota.has_type(Email),
               Quota.resource_type == ResourceType.OCTETS,
               Quota.scope == Scope.ACCOUNT
           )
       ).then(
           lambda found: Quota.get(
               found.ids,
               properties=[Quota.used, Quota.hard_limit]
           )
       )
   )
   _, storage = response.expect_all()
   room = min(
       (quota.hard_limit - quota.used for quota in storage.list),
       default=None
   )
   print("No limit" if room is None else f"{room} octets left")

It is one request: the query finds the quotas that limit the size of the
account's own mail, and the ``get`` fetches the two numbers of each. When
several apply, the least room is what the account has. Check it before
uploading something large, rather than have the server refuse the email with
``overQuota``. An account with no such quota has no limit that the server
tells of.

List the quotas, the fullest first
----------------------------------

.. code-block:: python

   response = await session.execute(
       Quota.query(
           filter=Quota.resource_type == ResourceType.OCTETS,
           sort=[Comparator("used", is_ascending=False), Quota.name],
           limit=10
       ).then(
           lambda found: Quota.get(
               found.ids
           )
       )
   )
   _, fullest = response.expect_all()
   for quota in fullest.list:
       print(quota.name, quota.used, quota.scope)

A query sorts by ``used`` and by ``name``, the two sorts RFC 9425 requires.
``Quota.used`` alone sorts the emptiest first, and a ``Comparator`` turns it
round. The filter keeps to one unit, so that the numbers compare.

Fetch only what changed
-----------------------

.. code-block:: python

   response = await session.execute(
       Quota.get()
   )
   answer = response.expect_first()
   quotas = {quota.id: quota for quota in answer.list}
   state = answer.state

Later, ask what changed since that state, and fetch no more than that:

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
   try:
       changes, updated = response.expect_all()
   except JMAPYMethodError as error:
       if error.type != "cannotCalculateChanges":
           raise
       print("The server can't say what changed: fetch every quota again")
   else:
       if changes.updated_properties == ["used"]:
           for quota in updated.list:
               print(quotas[quota.id].name, "now uses", quota.used)
       state = changes.new_state

``Quota.changes`` says which quotas were created, updated and destroyed since
``state``. When only their usage changed, its ``updated_properties`` is
``["used"]``, and the ``get`` after it fetches that property alone; otherwise it
is None, and the ``get`` fetches each updated quota whole. ``changes.created``
has the ids of new quotas to fetch, and ``changes.destroyed`` of those to
forget.

A server that doesn't keep track answers ``cannotCalculateChanges``, which
``expect_all`` raises. Stalwart always does.

Keep the quotas at hand
-----------------------

.. code-block:: python

   repository = await session.add_repo(Quota)
   for quota in await repository.get_all():
       print(quota.name, quota.used)

   await repository.refresh()
   for quota in await repository.get_all():
       print(quota.name, quota.used)

A repository keeps a copy of every quota, which the server's pushes bring up to
date before the next read. Where the server doesn't push the changes of
``Quota``, as Stalwart doesn't, ``refresh`` fetches them: call it before a read
that needs the usage as it is now.
