# CLAUDE.md

Guidance for working in this repository.

## Project

`queria` is the CLI and Python package for Queria's open data (data.queria.io), published on PyPI.

## Development

```bash
uv sync            # install dependencies
uv run pytest      # tests (tests marked `network` are excluded by default)
uv run queria --help
```

Tests against the production catalog run only when asked for: `uv run pytest -m network`.

## Tests and the network

Tests without the `network` marker may connect to loopback only. Any other connection fails with `NetworkBlocked` (`block_network` in `tests/conftest.py`).

Every host default points at production, so a test has to point at a stub explicitly: the `queria_api` fixture for the API, and the `gateway` fixture with `--storage-url` for public objects. DuckDB's httpfs and subprocesses are outside this guard, so the stubs use unresolvable `.invalid` hostnames.

## Releases

- Releases are made by python-semantic-release from the release workflow. Do not edit the version in `pyproject.toml` by hand.
- Conventional Commits decide the version: `feat` is a minor release, `fix` a patch. `docs`, `chore` and `ci` do not release.

## Documentation

User documentation lives at https://docs.queria.io. When you change CLI commands or options, the Python API (`queria.connect()`, `Connection`), or authentication and rate-limit behavior, update the matching docs pages in the same piece of work.
