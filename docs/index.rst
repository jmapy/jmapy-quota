jmapy-quota
===========

The JMAP Quotas capability (RFC 9425) for `jmapy
<https://jmapy.github.io/jmapy/>`_, the asyncio JMAP client. It adds one data
type, `.Quota`: a limit on what an account may hold and how much of it is used,
with its methods, filters and models, typed like the rest of jmapy.

.. warning::

   jmapy-quota is in beta. It is written from the specification, RFC 9425. Its
   tests run it against an in-memory server that follows the RFC, and it was
   tried against Stalwart as :ref:`on-stalwart` describes. But its authors
   don't use it in production, so it hasn't had the testing that real use
   gives. It is provided as is, with best-effort support, and its API may still
   change. If it misbehaves against your server, please open an `issue
   <https://github.com/jmapy/jmapy-quota/issues>`_.

.. code-block:: python

   async with start_session(
       login,
       QuotaCapability,
       MailCapability
   ) as session:
       response = await session.execute(
           Quota.get()
       )
       for quota in response.expect_first().list:
           print(quota.name, quota.used, quota.hard_limit, quota.resource_type)

That prints each quota of the account that counts mail: its name, how much is
used, and the limit, in octets or as a count of objects.

Install
-------

.. code-block:: console

   $ pip install jmapy-quota

This installs jmapy too, and ``uv add jmapy-quota`` works the same. It needs
Python 3.12 or later, and installs as ``jmapy.capability.quota``.

.. toctree::
   :maxdepth: 2

   usage
   examples
   api

.. toctree::
   :caption: Other jmapy packages

   jmapy <https://jmapy.github.io/jmapy/>
   jmapy-mail <https://jmapy.github.io/jmapy-mail/>
   jmapy-submission <https://jmapy.github.io/jmapy-submission/>
   jmapy-vacationresponse <https://jmapy.github.io/jmapy-vacationresponse/>
   jmapy-mdn <https://jmapy.github.io/jmapy-mdn/>
   jmapy-contacts <https://jmapy.github.io/jmapy-contacts/>
   jmapy-sieve <https://jmapy.github.io/jmapy-sieve/>
   jmapy-stalwart <https://jmapy.github.io/jmapy-stalwart/>
