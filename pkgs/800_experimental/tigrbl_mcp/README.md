# tigrbl-mcp

<!-- readme-standards:begin branding -->
<p align="center"><a href="https://github.com/tigrbl/tigrbl"><img src="https://raw.githubusercontent.com/tigrbl/tigrbl/master/assets/tigrbl.brand.theme.svg" alt="Tigrbl" width="300"></a></p>
<p align="center"><strong>tigrbl-mcp</strong></p>
<p align="center">Experimental low-level MCP SDK integration for Tigrbl operations.</p>
<p align="center">
<a href="https://pypi.org/project/tigrbl-mcp/"><img alt="pypi: tigrbl-mcp" src="https://img.shields.io/pypi/v/tigrbl-mcp?labelColor=1E293B&amp;color=1D4ED8"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/800_experimental/tigrbl_mcp/pyproject.toml"><img alt="Source version: 0.4.0" src="https://img.shields.io/static/v1?label=Source%20version&amp;message=0.4.0&amp;labelColor=1E293B&amp;color=4338CA"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/800_experimental/tigrbl_mcp/pyproject.toml"><img alt="Python: &gt;=3.10,&lt;3.15" src="https://img.shields.io/static/v1?label=Python&amp;message=%3E%3D3.10%2C%3C3.15&amp;labelColor=1E293B&amp;color=0F766E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/800_experimental/tigrbl_mcp/pyproject.toml"><img alt="Layer: 800_experimental" src="https://img.shields.io/static/v1?label=Layer&amp;message=800_experimental&amp;labelColor=1E293B&amp;color=6D28D9"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/800_experimental/tigrbl_mcp/README.md#lifecycle-and-migration"><img alt="Lifecycle: experimental" src="https://img.shields.io/static/v1?label=Lifecycle&amp;message=experimental&amp;labelColor=1E293B&amp;color=6D28D9"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/800_experimental/tigrbl_mcp/LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/static/v1?label=License&amp;message=Apache-2.0&amp;labelColor=1E293B&amp;color=86198F"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/800_experimental/tigrbl_mcp/NOTICE"><img alt="Notice: attribution" src="https://img.shields.io/static/v1?label=Notice&amp;message=attribution&amp;labelColor=1E293B&amp;color=86198F"></a>
</p>
<p align="center">
<a href="https://pypi.org/project/tigrbl-mcp/"><img alt="Monthly PyPI downloads: tigrbl-mcp" src="https://img.shields.io/pypi/dm/tigrbl-mcp?labelColor=1E293B&amp;color=0E7490"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/800_experimental/tigrbl_mcp/README.md"><img alt="README hits: tigrbl-mcp" src="https://hits.sh/github.com/tigrbl/tigrbl/pkgs/800_experimental/tigrbl_mcp/README.md.svg?label=README%20hits&amp;labelColor=1E293B&amp;color=0E7490"></a>
</p>
<p align="center">
<a href="https://github.com/tigrbl/tigrbl/actions/workflows/readme-standards.yml"><img alt="README standards: CI gate" src="https://img.shields.io/static/v1?label=README%20standards&amp;message=CI%20gate&amp;labelColor=1E293B&amp;color=1D4ED8"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/800_experimental/tigrbl_mcp/docs/readme/test_examples.py"><img alt="Tests: example source" src="https://img.shields.io/static/v1?label=Tests&amp;message=example%20source&amp;labelColor=1E293B&amp;color=0F766E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/pkgs/800_experimental/tigrbl_mcp/README.md#certification-status"><img alt="Certification: not certified" src="https://img.shields.io/static/v1?label=Certification&amp;message=not%20certified&amp;labelColor=1E293B&amp;color=92400E"></a>
<a href="https://github.com/tigrbl/tigrbl/blob/master/tools/readme/POLICY.md"><img alt="Governance: repository policy" src="https://img.shields.io/static/v1?label=Governance&amp;message=repository%20policy&amp;labelColor=1E293B&amp;color=4338CA"></a>
<a href="https://github.com/tigrbl/tigrbl/actions/workflows/readme-standards.yml"><img alt="Evidence: source and CI" src="https://img.shields.io/static/v1?label=Evidence&amp;message=source%20and%20CI&amp;labelColor=1E293B&amp;color=6D28D9"></a>
</p>
<p align="center"><a href="#overview">Overview</a> · <a href="#installation">Installation</a> · <a href="#quick-start">Quick Start</a> · <a href="#usage">Usage</a> · <a href="#public-api-and-import-surfaces">API</a> · <a href="#contributing">Contributing</a> · <a href="#governance">Governance</a> · <a href="#license">License</a></p>
<!-- readme-standards:end branding -->

---

## Overview

### Summary

Add a Model Context Protocol (MCP) endpoint to your existing Tigrbl backend.
Keep serving REST, JSON-RPC and your other routes on the same port. MCP
clients see only the operations you explicitly expose as tools.

```python
from tigrbl_mcp import TigrblMCP

# app is your initialized Tigrbl application.
service = TigrblMCP.from_app(app, name="my-app")
application = service.wrap_asgi(app)
```

Export `application` as your server's ASGI target. The wrapper sends HTTP
requests for exactly `/mcp` to MCP and forwards other requests to `app`.
It runs the MCP session manager during the host's lifespan. Keep lifespan
enabled. For remote use, [apply authentication](#best-practices) before
requests reach MCP.

### Why This Package

With `TigrblMCP.from_app()`, your initialized app supplies both the tool
schemas and the RPC handlers. You choose which operations clients can see.

### When to Use

Use [Streamable HTTP](#quick-start) for clients that connect to a running
service. Choose [stdio](#stdio) when a local client launches a subprocess.

### Features

- Project opted-in operations with `from_app()`.
- Supply custom tool handlers with `define()` and `derive()`.
- Register resources, resource templates and prompts through surface providers.

### Non-Goals

The adapter leaves authentication, authorization and deployment to your app.

---

## Getting Started

The [quick start](#quick-start) adds MCP to a local notes API and reads a tool-created note via REST.
To reuse your own tables, see [Add MCP to an existing app](#add-mcp-to-an-existing-app).

### Prerequisites

Use Python 3.10–3.14. The checkout walkthrough uses uv and Python 3.12.

### Installation

**For this walkthrough**, use the PR checkout. The published 0.4.0 package
predates `from_app()` and `wrap_asgi()`. The demo table and scripts live in the repository.
From the repository root, run

```bash
cd pkgs/800_experimental/tigrbl_mcp
uv sync --locked --package tigrbl-mcp --python 3.12
```

**For the released API** (`define`, `make`, `derive`), choose one of these
commands in your own project. The Python import is `tigrbl_mcp`.

#### uv

<!-- readme-standards:begin installation.uv -->
```bash
uv add tigrbl-mcp
```
<!-- readme-standards:end installation.uv -->

#### pip

<!-- readme-standards:begin installation.pip -->
```bash
python -m pip install tigrbl-mcp
```
<!-- readme-standards:end installation.pip -->

#### Poetry

<!-- readme-standards:begin installation.poetry -->
```bash
poetry add tigrbl-mcp
```
<!-- readme-standards:end installation.poetry -->

### Quick Start

In the package directory, start the notes API with MCP enabled.

```bash
uv run --locked --package tigrbl-mcp python -m docs.readme.quick_start
```

The module imports the opted-in `Note` table from [app.py](app.py).
Its in-memory database lasts until you stop the process.

#### Example

<!-- readme-standards:begin example.quick-start -->
Source: [docs/readme/quick_start.py](https://github.com/tigrbl/tigrbl/blob/master/pkgs/800_experimental/tigrbl_mcp/docs/readme/quick_start.py).

```python
import uvicorn
from tigrbl.factories.app import deriveApp
from tigrbl.factories.engine import mem
from tigrbl_mcp import TigrblMCP

from app import Note  # Demo table from this checkout


def build_app(*, enable_mcp=True):
    App = deriveApp(
        title="Notes", version="1.0", engine=mem(async_=False), tables=(Note,)
    )
    app = App()
    app.initialize()
    if not enable_mcp:
        return app
    service = TigrblMCP.from_app(app, name="notes")
    return service.wrap_asgi(app)


if __name__ == "__main__":
    uvicorn.run(build_app(), host="127.0.0.1", port=8000, lifespan="on")
```
<!-- readme-standards:end example.quick-start -->

#### Expected Result

One process serves all of these paths on `http://127.0.0.1:8000`.

| Path | Handler | Try it |
| --- | --- | --- |
| `/note` | Tigrbl REST | Open `http://127.0.0.1:8000/note` to list notes. |
| `/rpc` | Tigrbl JSON-RPC | Keep using your existing RPC client. |
| `/mcp` | MCP Streamable HTTP | Connect an MCP client to `http://127.0.0.1:8000/mcp`. |

With `build_app(enable_mcp=False)`, the original Tigrbl app serves its routes
without the MCP wrapper.

---

## Usage

### Common Workflows

Leave the API running. In a second terminal in the same package directory,
run this client. It discovers tools, creates a note over MCP, then uses the
returned ID to fetch the same record through the REST API.

```bash
uv run --locked --package tigrbl-mcp python docs/readme/usage.py
```

<!-- readme-standards:begin example.usage -->
Source: [docs/readme/usage.py](https://github.com/tigrbl/tigrbl/blob/master/pkgs/800_experimental/tigrbl_mcp/docs/readme/usage.py).

```python
import asyncio

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def main(http_client):
    async with streamable_http_client(
        "http://127.0.0.1:8000/mcp", http_client=http_client
    ) as streams:
        async with ClientSession(streams[0], streams[1]) as client:
            await client.initialize()
            tools = await client.list_tools()
            print(sorted(tool.name for tool in tools.tools))
            result = await client.call_tool(
                "create_note", {"title": "First note", "body": "Hello from MCP"}
            )
            if result.isError:
                raise RuntimeError(result.content)
            note_id = result.structuredContent["id"]

    response = await http_client.get(f"http://127.0.0.1:8000/note/{note_id}")
    response.raise_for_status()
    print("Read via REST:", response.json()["title"])


async def run():
    async with httpx.AsyncClient() as client:
        await main(client)


if __name__ == "__main__":
    asyncio.run(run())
```
<!-- readme-standards:end example.usage -->

The client prints

```text
['create_note', 'list_notes', 'read_note']
Read via REST: First note
```

Refresh `/note` to see the new record. Stop the API with Ctrl+C when finished.

<a id="add-mcp-to-an-existing-app"></a>

**Add MCP to an existing app**

1. Set `extra` on each `OpSpec` you want to expose before initializing the app.
   For example, add this argument to your existing read operation.

   ```python
   extra={"mcp": {"expose": True, "name": "read_note", "read_only": True}}
   ```

2. After your app finishes initialization, create the service once.

   ```python
   from tigrbl_mcp import TigrblMCP

   service = TigrblMCP.from_app(app, name="my-app")
   print([tool.name for tool in service.catalog])
   ```

3. Wrap the existing ASGI entry point. If you already have an ASGI dispatcher
   for OAuth or other routes, pass that dispatcher as the host. Here
   `require_mcp_auth` is your own middleware factory.

   ```python
   application = service.wrap_asgi(app, middleware=require_mcp_auth)
   ```

   Continue serving `application` with your usual ASGI server. When MCP is
   disabled, export the original app. Reserve the exact `/mcp` path for MCP.

**Separate MCP process**

If your gateway routes `/mcp` to a dedicated upstream, use
`service.asgi_app("streamable-http")` there. It returns a Starlette app
serving only MCP. The call prints nothing and opens no socket. Run that
app with lifespan enabled and configure your gateway to preserve the path.
Use shared persistent storage if both processes need the same records.

<a id="stdio"></a>

**Stdio**

Replace the HTTP startup lines with `asyncio.run(service.run_stdio())` in a
synchronous script, or `await service.run_stdio()` inside an async entry point.
Configure the client to launch the script and reserve stdout for MCP messages.
`service.asgi_app("stdio")` returns `None`.

To try the bundled demo with resources and prompts, set the client's working
directory to this package directory, command to `uv` and arguments to
`["run", "--locked", "--package", "tigrbl-mcp", "python", "server.py", "--transport", "stdio"]`.

### Configuration

`from_app()` uses the registered table and operation names for RPC dispatch.
Tool names default to lowercase `<table>_<alias>`. Set `name` to override
the default and `description` to tell clients when to use the tool.
For custom argument handling, see the explicit factories in [app.py](app.py)
and the launcher in [server.py](server.py).

### Error Handling

| Symptom | What to check |
| --- | --- |
| Empty tool list | Register the table and set `extra["mcp"]["expose"]` to boolean `True` before initialization. |
| Duplicate tool name | Choose distinct names after lowercasing. |
| HTTP initialization fails | Wait for startup, check the `/mcp` path and enable ASGI lifespan. |
| Tool call fails | Inspect `result.content` when `result.isError` is true and compare the arguments with the tool's `inputSchema`. |

### Best Practices

Keep the unauthenticated example on loopback. The wrapper dispatches
`/mcp` before middleware inside the host. Wrap the combined application
with shared authentication, or pass an ASGI middleware factory to
`wrap_asgi(..., middleware=...)` for MCP-specific access checks.

Keep OAuth discovery and token routes on the host. Enforce per-tool
permissions in your handlers. `from_app()` forwards arguments to RPC without
adding the caller's HTTP identity. For principal-aware handlers, use
`define()` and `derive()` with your own factories. Tool annotations such as
`read_only` are hints.

---

## Package Boundary

### What It Owns

Experimental low-level MCP SDK integration for Tigrbl operations.

### Public API and Import Surfaces

TigrblMCP operation projection and SDK server integration. See the project source and existing examples above for supported call signatures.

### Entry Points

<!-- readme-standards:begin entry-points -->
This package declares no command-line, GUI, or plugin entry points in its manifest.
<!-- readme-standards:end entry-points -->

### Injected Dependencies

The direct installation dependencies are `mcp`, `tigrbl`, `tigrbl-core`, `starlette` and `uvicorn`. These declarations do not imply automatic provider selection. Pass collaborators through the explicit constructors or call signatures in [package source](https://github.com/tigrbl/tigrbl/blob/master/pkgs/800_experimental/tigrbl_mcp/pyproject.toml).

### Protocol Consumers

No direct package-manifest dependency on `tigrbl-mcp` was found in the audited three-repository inventory. External consumers may still use its documented imports or commands.

### Extensions

For `tigrbl-mcp`, use the source-declared public interfaces (the checkout commands documented in Quick Start) when composing or extending behavior. Its entry-point section below is authoritative for registered plugins; no additional extension loader is inferred from the package name.

---

## Operations and Readiness

### Operational Requirements

Operate `tigrbl-mcp` according to its actual entry points and collaborators. The dependency and Python requirements in the [manifest](https://github.com/tigrbl/tigrbl/blob/master/pkgs/800_experimental/tigrbl_mcp/pyproject.toml) are prerequisites; deployment topology, credentials, and readiness remain the responsibility of the consuming application unless explicitly documented above.

### Health and Observability

This README does not establish a standalone health endpoint for `tigrbl-mcp`. Observe the concrete caller’s results, exceptions, and existing test reports. An application that embeds this package must define its own health and telemetry contract.

### Security and Resource Limits

Apply the input, credential, and resource constraints implemented in [package source](https://github.com/tigrbl/tigrbl/blob/master/pkgs/800_experimental/tigrbl_mcp/pyproject.toml). The `tigrbl-mcp` README gate is a documentation check, not a security review or a substitute for the implementation’s limits and caller authorization.

### Compatibility

This source version of `tigrbl-mcp` declares Python `>=3.10,<3.15`. Consult its dependency constraints before upgrading. Source-version and registry-version badges have separate meanings; this migration makes no additional platform or interoperability certification claim.

---

## Verification

### Tests

Run `python -m pytest docs/readme/test_examples.py` from the `tigrbl-mcp` package directory for the maintained example source checks (Python compilation and non-Python file presence). Existing package tests include:

- [tests/test_tigrbl_mcp_server.py](https://github.com/tigrbl/tigrbl/blob/master/pkgs/800_experimental/tigrbl_mcp/tests/test_tigrbl_mcp_server.py)

The repository README gate also checks the required heading tree, metadata, managed fragments, and referenced files.

### Certification Status

No independent release qualification is claimed by this README. Inspect current
repository test results and the applicable release gates before deployment.

### Evidence

The [README standards CI](https://github.com/tigrbl/tigrbl/actions/workflows/readme-standards.yml) records mechanical documentation results for its tested commit. The [package source](https://github.com/tigrbl/tigrbl/blob/master/pkgs/800_experimental/tigrbl_mcp/pyproject.toml) and example sources support the package-boundary description; external runtime behavior requires its own test evidence.

---

## FAQ

### Why

**Why select this package?** `tigrbl-mcp` provides experimental low-level MCP SDK integration for Tigrbl operations; use its own API boundary rather than assuming neighboring packages are bundled or configured automatically.

### How

**How do I start?** Install or synchronize the environment under Getting Started, follow the maintained example for `tigrbl-mcp`, and consult [package source](https://github.com/tigrbl/tigrbl/blob/master/pkgs/800_experimental/tigrbl_mcp/pyproject.toml) for the exact types and signatures involved.

### When

**When should I validate an upgrade?** Recheck `tigrbl-mcp` whenever its source version, declared collaborators, configuration, or caller changes. Run relevant behavioral tests in addition to the README gate before promotion.

---

## Documentation and Related Packages

### More Documentation

- [Tigrbl documentation](https://github.com/tigrbl/tigrbl/tree/master/docs)
- [Project source](https://github.com/tigrbl/tigrbl/tree/master/pkgs/800_experimental/tigrbl_mcp)

### Related Packages

See [the workspace package catalog](https://github.com/tigrbl/tigrbl/tree/master/pkgs)
and the dependencies in [pyproject.toml](pyproject.toml).

### Project Links

<!-- readme-standards:begin project-links -->
- [pypi: tigrbl-mcp](https://pypi.org/project/tigrbl-mcp/)
<!-- readme-standards:end project-links -->

Report reproducible issues at [GitHub](https://github.com/tigrbl/tigrbl/issues)
or discuss usage on [Discord](https://discord.gg/K4YTAPapjR).

---

## Contributing

### How to Contribute

Follow the [contribution guide](https://github.com/tigrbl/tigrbl/blob/master/CONTRIBUTING.md) and include a focused example or regression for changes to `tigrbl-mcp`. Keep package behavior, its documented boundary, and its tests aligned.

### Development Setup

Work from the `pkgs/800_experimental/tigrbl_mcp` checkout. Synchronize its declared development environment with uv, then run the relevant package tests and `python -m pytest docs/readme/test_examples.py`. The repository’s dedicated README job installs `readme-standards==0.1.3` without resolving unrelated runtime packages.

### Notes for Maintainers

**Explicit MCP handlers**

`TigrblMCP.derive()` registers the two operation-backed handlers:

- `list_tools`
- `call_tool`

The note surface provider registers:

- `list_resources`
- `list_resource_templates`
- `read_resource`
- `list_prompts`
- `get_prompt`

Registering these handlers directly causes the low-level SDK to advertise the
corresponding MCP server capabilities during initialization.

**Factory vocabulary**

```python
NOTE_MCP = TigrblMCP.define(...)
service = await TigrblMCP.make(NOTE_MCP, engine=mem(async_=False))
derived = TigrblMCP.derive(NOTE_MCP, existing_app)
server = service.provide()
```

The verbs have deliberately distinct contracts:

- `define(...) -> TigrblMCPDefinition` validates and freezes declarative input.
- `make(...) -> TigrblMCP` constructs and initializes a derived `TigrblApp`, then
  delegates to `derive`.
- `derive(definition, app) -> TigrblMCP` projects an existing initialized app
  onto a low-level MCP `Server`.
- `service.provide() -> Server` exposes that already-derived SDK server.

`provide` is therefore not a factory alias like `define`, `make`, or `derive`.
It is an instance-level provisioning/accessor boundary. It performs no creation,
initialization, registration, or derivation.

**ASGI scope by transport**

See the [HTTP walkthrough](#quick-start) and [stdio instructions](#stdio).
The [server tests](tests/test_tigrbl_mcp_server.py) exercise both transports.

**Surface Coverage**

| Surface | Value |
| --- | --- |
| Project | `tigrbl-mcp` |
| Python requirement | `>=3.10,<3.15` |
| Python range | 3.10 \| 3.11 \| 3.12 \| 3.13 \| 3.14 |
| Source/import surface | `tigrbl_mcp/__init__.py` |

Supported Python versions: 3.10 | 3.11 | 3.12 | 3.13 | 3.14.

**Workspace documentation**

This README is the package-local distribution entry point. See [workspace documentation](../../../docs/README.md), [current conformance target](../../../docs/conformance/CURRENT_TARGET.md), [package catalog](../../../docs/developer/PACKAGE_CATALOG.md), [package layout](../../../docs/developer/PACKAGE_LAYOUT.md), and [SSOT registry](../../../.ssot/registry.json).

---

## Governance

### Ownership and Decision Making

Changes to `tigrbl-mcp` follow the maintainer review process of [tigrbl/tigrbl](https://github.com/tigrbl/tigrbl) and its contribution guide. Author attribution remains in the [manifest](https://github.com/tigrbl/tigrbl/blob/master/pkgs/800_experimental/tigrbl_mcp/pyproject.toml); this README does not assign new publishing or administrative authority.

### Standards and Policies

`tigrbl-mcp` follows the versioned [package-guide-v1 outline](https://github.com/groupsum/readme-standards/blob/master/docs/outline.md). All fixed headings, hierarchy, order, separators, and package-specific branding are checked by CI; reviewers assess the accuracy and usefulness of authored claims.

### Lifecycle and Migration

Source and published versions are identified separately in the branding badges above. This change standardizes documentation and adds a development-only gate; it does not publish a new runtime version or declare a previously unpublished package released. Preserve explicit deprecation and replacement instructions where present.

---

## License and Attribution

### License

<!-- readme-standards:begin license -->
Licensed under `Apache-2.0`. See [LICENSE](https://github.com/tigrbl/tigrbl/blob/master/pkgs/800_experimental/tigrbl_mcp/LICENSE).
<!-- readme-standards:end license -->

[Apache 2.0](LICENSE). See [NOTICE](NOTICE) for attribution.

![License](https://img.shields.io/badge/license-Apache%202.0-525252)

### Notices

<!-- readme-standards:begin notices -->
See [NOTICE](https://github.com/tigrbl/tigrbl/blob/master/pkgs/800_experimental/tigrbl_mcp/NOTICE) for attribution.
<!-- readme-standards:end notices -->
