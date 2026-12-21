# jmapy-quota

> **Beta.** jmapy-quota is written from the specification, RFC 9425. Its tests
> run it against an in-memory server that follows the RFC, and it was tried
> against Stalwart as the
> [documentation](https://jmapy.github.io/jmapy-quota/usage.html#on-stalwart)
> describes. But its authors don't use it in production, so it hasn't had the
> testing that real use gives. It is provided as is, with best-effort support,
> and its API may still change. If it misbehaves against your server, please
> open an [issue](https://github.com/jmapy/jmapy-quota/issues).

The JMAP Quotas capability (RFC 9425) for
[jmapy](https://github.com/jmapy/jmapy), the asyncio JMAP client. Pass
`QuotaCapability` to `start_session`, and a session's requests can read the
limits on what an account may hold and how much of each is used, with the
`Quota` data type:

 - Every method of RFC 9425: `Quota/get`, `/changes`, `/query` and
   `/queryChanges`. Quotas are read-only: the RFC has no `Quota/set`, and
   leaves setting them to the server's administration.
 - Every filter condition, such as `Quota.has_type(Email)` and
   `Quota.scope == Scope.ACCOUNT`, and the `updated_properties` of
   `Quota.changes`, with which a request fetches only the usage when only the
   usage changed.
 - The quotas of every capability the session has. A server gives a request the
   quotas of the data types whose capabilities it names, so a request for
   quotas names all of the session's by itself.

It installs under the `jmapy.capability` namespace, as
`jmapy.capability.quota`.

## Quick Example

```py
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
            print(
                quota.name,
                f"{quota.used} of {quota.hard_limit} {quota.resource_type}",
                "for " + ", ".join(quota.types)
            )
            if quota.warn_limit is not None and quota.used >= quota.warn_limit:
                print("  nearly full")


asyncio.run(main())
```

`Quota.get()` without ids fetches every quota of the account. Each says what it
counts, in `types`, such as `Email`; the unit, in `resource_type`, which is
`octets` or `count`; how much is used; and the limits: at `hard_limit` the
server refuses to store more, and `warn_limit` and `soft_limit` are lower marks
that a quota may have. `MailCapability` is jmapy-mail's (`pip install
jmapy-mail`), and is there because a server lists only the quotas that count
the data types of the capabilities a session has: with `QuotaCapability` alone,
a server that follows RFC 9425 closely, as Stalwart 1.3 does, lists none.
jmapy's [documentation](https://jmapy.github.io/jmapy/) explains sessions,
logins and requests.

## Installation

```sh
pip install jmapy-quota
```

This installs jmapy too. jmapy-quota needs Python 3.12 or later. It is pure
Python, so the same wheel installs on every platform.

## Documentation

The documentation is at <https://jmapy.github.io/jmapy-quota/>: how to use it with
jmapy, examples of common operations, and the API reference.

## License

jmapy-quota is released under the
[MIT License](https://github.com/jmapy/jmapy-quota/blob/main/LICENSE).
Copyright (c) 2026 Nathan Zilora.

## Contributing

Bug reports and pull requests are welcome: open an
[issue](https://github.com/jmapy/jmapy-quota/issues) or a
[pull request](https://github.com/jmapy/jmapy-quota/pulls) on GitHub. A pull
request needs CI to pass, which includes every test at 100% line and branch
coverage, so a change comes with tests for what it adds.

### Setting up

The easiest way is the Nix flake, which takes Python from nixpkgs at the
version in `.python-version` and builds every dependency from `uv.lock`. With
direnv, run `direnv allow` once; without it, use `nix develop`. The dev shell
provides Python, uv and nixfmt, runs `uv sync` if there is no `.venv` yet, and
points git at `.githooks`. Its pre-commit hook runs `nix fmt`, the ruff,
basedpyright and docs checks and the tests, and stages the fixes.

```sh
nix flake check   # sandboxed: every test with 100% coverage, ruff, basedpyright, the docs
nix fmt           # ruff's safe fixes and formatting, nixfmt
nix build         # Python with the library installed, in ./result
nix build .#dist  # the wheel and sdist, in ./result
nix flake update  # upgrade the flake inputs; `uv sync --upgrade` for Python packages
```

Nix only sees files tracked by git, so `git add` new files before running these.

Without Nix, uv is enough: `uv sync` installs the dependencies from `uv.lock`.

```sh
uv run pytest --cov     # the tests, in parallel, with the coverage report
uv run ruff check .     # lint, and `uv run ruff format .` to format
uv run basedpyright     # type-check
uv run --group docs sphinx-build -W docs docs/_build   # the docs
```

The tests never reach a real server. `tests/fakes.py` has an in-memory JMAP
server with quotas, which a test sets as an administrator would and uses up as
an account would. It answers the four methods of RFC 9425 as the RFC specifies,
with the rule that leaves out the types, and the quotas, of capabilities a
request doesn't name, and it can be told to refuse `Quota/changes` and
`Quota/queryChanges` as Stalwart does. The scenario tests in
`tests/test_scenarios.py` run it on 127.0.0.1 and drive it through a real jmapy
session, so the requests go over HTTP and their answers come back through this
library's models. The other test files check the arguments each method sends
and the models that read the answers. `uv run pytest -n0` runs them in one
process, for a debugger.

### CI and releases

GitHub Actions runs `.github/workflows/ci.yml` for every pull request and every
push. It runs Build (`build.yml`), which makes the sdist and the wheel, then
Test (`test.yml`), which runs ruff, basedpyright and every test at 100%
coverage, builds the docs, and installs the wheel on its own under each
supported Python to run the suite against it. jmapy-quota is pure Python, so the
one wheel is for every platform. A push to `main` also deploys the docs to
GitHub Pages.

To release, bump `version` in `pyproject.toml`, merge it to `main`, and push a
tag of the same version, such as `1.0.1`, on that commit. CI then builds and
tests it again, checks that the tag is the version and is on `main`, and
publishes the sdist and the wheel to PyPI through trusted publishing.
