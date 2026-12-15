# Linux amd64 serving image benchmark

Run these commands from the workspace root. Both image targets use the same
pinned Python base and Uvicorn configuration.

```powershell
$benchmark = 'pkgs/210_tests/tigrbl_tests/benchmarks/serving_image'
docker build --platform linux/amd64 --target warm -t tigrbl-items-warm:linux-amd64 -f "$benchmark/Dockerfile" .
Get-Content -Raw "$benchmark/probe.py" | docker run --rm -i --platform linux/amd64 tigrbl-items-warm:linux-amd64 python - python -m warm_app
```

The hot image takes a prebuilt, runner-compatible `app.bin`. Give Docker a
separate named context containing the artifact. The working tree currently
provides general executable graph lowering but has no general native emitter
that produces this artifact yet.

```powershell
docker build --platform linux/amd64 --target hot --build-context program=./artifact -t tigrbl-items-hot:linux-amd64 -f "$benchmark/Dockerfile" .
Get-Content -Raw "$benchmark/probe.py" | docker run --rm -i --platform linux/amd64 tigrbl-items-hot:linux-amd64 python - --standalone tgpkhot serve --program /app/app.bin
```

## Object-link readiness

With the workspace packages installed, run the report from the benchmark
directory. The probe initializes the unchanged Items fixture in a temporary
directory and checks symbols against the base interpreter's standard library.
Use `--all-blockers` for every blocker and its path from an app root.

```sh
cd pkgs/210_tests/tigrbl_tests/benchmarks
python -m serving_image.link_items_probe --all-blockers
```

The report classifies local relocation records. An embedded record can refer
to a blocked object, and a startup recipe is an obligation for the future
loader. A report with unresolved references cannot authorize native export.

## Saved-plan replay

The replay image packages the unchanged Items bootstrap, schema views recorded
during bootstrap, and the full packed kernel plan. Serving uses the same
installed CPython and Tigrbl dependencies. Use only a locally built, trusted
replay archive since the proof uses Python pickle for the plan.

```powershell
$benchmark = 'pkgs/210_tests/tigrbl_tests/benchmarks/serving_image'
docker build --platform linux/amd64 --target replay -t tigrbl-items-replay:linux-amd64 -f "$benchmark/Dockerfile" .
Get-Content -Raw "$benchmark/probe.py" | docker run --rm -i --platform linux/amd64 tigrbl-items-replay:linux-amd64 python - --saved-plan python -m replay_items serve /app/items-replay.zip
```

The probe checks that a fresh process loaded the bootstrap from the archive,
served REST and JSON-RPC, and reported zero compiler calls. It also exercises a
templated route and verifies that records persisted in the fresh database.

## Replay resources and protocol coverage

Use repeatable `--resource` options for files or directories relative to the
bootstrap source directory. The loader verifies checksums and stages the files
beside the bootstrap so filesystem APIs and static mounts can read them. For
modules that construct the app on import, `--app-attribute` selects its name.

With the workspace and `cloudpickle` installed, run each command in a separate
Python process.

```powershell
Set-Location pkgs/210_tests/tigrbl_tests/benchmarks/serving_image
python -m replay_items export replay_surface_fixture.py surface-replay.zip --app-attribute app --resource replay_assets
python -m probe_replay_surfaces
python -m probe_replay_surfaces surface-replay.zip
```

The probe exercises framework-dispatched WebSocket JSON-RPC, WebTransport
stream and datagram events, dependency and hook order, rollback, the live trace
sink, diagnostic routes, and a packaged static asset.

## Native backend verification

On Linux/amd64 with CPython 3.13, its headers, and a C compiler, the kernel's
`test_executable_native.py` exercises direct C emission, a linked helper call,
and coroutine suspension against the `tgpkhot` loader.

```sh
tigrbl export --app path/to/module.py:app --output app.bin --discovery-report app-discovery.json
tgpkhot serve --program app.bin
```

The current emitter accepts a subset of Python functions used as ASGI entry
points and reports unsupported code at export. The optional discovery report
records the callable inventory before emission, including closures, exception
regions, and registered inner operation targets. Repeat `--resource` for files or
directories to embed and materialize at artifact startup. The startup binder
reconstructs captured Python metaclasses and their descriptor state. Native
exports can embed extension modules whose ELF dependencies are provided by the
target ABI. The build uses `readelf` to check that dependency boundary. The
discovery report lists the extensions resolved and includes a
`native_preflight` section with the checks performed, blockers, and their
paths from the captured app. The compiler continues checking independent
branches after it finds an unsupported instruction or binding. When Tgpkhot
is installed beside the exporter, the facade checks a successful binary in
an isolated Python process before writing it to the requested path.

The startup linker accepts a native constructor when its reduction method
returns the same type and a tuple of arguments. It populates linked argument
containers first. Standard-library modules and verified native exports use
the target CPython runtime. Explicit imports from already loaded modules can bind
captured symbols in private namespaces. This includes relative imports.
Dynamic targets and whole-module escapes still need a verified binding.

The native binder supports positional-only and keyword-only arguments,
variadic arguments and captured defaults. Nested definitions with supported
attributes are compiled from code objects. Each invocation binds its own
environment. The Linux tests also cover shared closure cells, comprehensions,
annotated nested functions, mutable globals, class namespaces, generator
suspension, async iteration and explicit async closure. Code objects retained
as data (for example as dictionary keys) are reconstructed as CPython
metadata. Function construction still requires a native body. The runtime
does not call an interpreter to execute those code objects.

### Native behavior analysis

The CPython 3.13 backend propagates literal local values through control-flow
joins and normal returns of direct captured functions. A known result can
select a branch. Direct positional calls with literal arguments can share
a specialized body when those arguments eliminate a conditional. Nested
calls that compute other arguments retain their execution order. Calls
are still emitted, so their effects and exceptions
remain observable. Unknown calls, conflicting predecessors and exception
edges retain conservative behavior. This does not prove that every method
on a captured class is reachable.

A private module projection can serve a plain top-level import when every
use of its local alias is a verified attribute read. The compiler fuses
captured import operands within a single basic block. Frame operations
include optimized-function locals snapshots, constant-key global reads
and zero-argument super with a class cell. Literal eval and exec bodies
with supported names and instructions compile into separate native bodies.
Dynamic source and unsupported namespace escapes remain export errors.

Inspect `native_preflight.analysis` for analyzed blocks, direct calls,
proven branches, import fusions, and payload sizes. Counts are per body
checked, including diagnostic passes on a failed build. Payload counts
describe embedded bytes before ELF linking, not total artifact size.
Equal byte strings and files share storage. Compressible payloads are
inflated once during startup. The artifact remains a loadable ELF library.

### Receiver retention and finite imports

The `inventory.reachability.behavior` section describes which methods and
scalar fields were omitted, plus reasons for retaining receivers. The proof
starts from captured bound entry points. It follows named method calls on
a receiver with ordinary classes and an instance dictionary. The alias
worklist tracks positional and keyword arguments, fast locals across
branches, captured cells, global reads and synchronous return aliases.
It revisits callers when a helper or property can return the receiver.
Each call context is identified by the function and paths from its
parameter slots to the receiver. Paths can traverse plain instance fields,
dictionary keys, sequence positions, and variadic arguments. The analysis
merges possible paths at branch joins and follows shared objects through
synchronous returns. It does not execute accessors to discover state.

The report counts distinct container operations under `heap_sites` and
captured paths under `captured_paths`. It records classes holding references
under `carrier_types`. Dynamic indices, unsupported mutations, ambiguous
dispatch, externally observable writes, and paths exceeding the analysis
limits prevent pruning. A write into a caller-supplied mapping can make
methods observable even after the gateway returns.
It resolves inherited methods in MRO order and follows property getters
without invoking them during export. A base class referenced elsewhere
retains its methods.
The `alias_flow` entries list the analyzed contexts, edges, returned
aliases and any unresolved consumers, with bytecode offsets when available.
A retained receiver can still have partially analyzed calls. Reflection,
dynamic attribute dispatch, unresolved external aliases, custom attribute
hooks, and unsupported layouts keep the receiver intact. Discovery and
startup use the same omission set. Other roots can still keep a method live.

For direct `__import__` calls on simple names, the compiler can select among
already captured top-level modules using a runtime local. The alternatives
must be finite and every projected attribute must exist. A growing set
widens to unknown after 32 distinct names. Unknown or missing targets
keep the export unresolved. The compiler does not execute import hooks.
Literal source propagated into a supported generated body can also expose
additional global references to discovery. A private module alias cannot
escape through that body's locals or reflective namespace operations.

### Startup resources and ownership

Inspect `inventory.reachability` for the strong closure from all captured
roots, runtime symbols, weak-only targets and resource groups. The closure
is conservative. It includes class namespaces and callbacks that might be
invoked dynamically. It does not prove every captured function will run.

A provider can declare `__tgpkhot_startup__ = ("restore", ("handle",), "snapshot")`
on its class. The optional synchronous snapshot method runs during native
export and returns bytes. Inventory alone does not invoke it. A synchronous
restore method receives those bytes, or no arguments if snapshot is omitted.
The native loader calls it once after filling object state with the declared
fields cleared. The restored fields must be non-null and preserve aliasing.
External aliases and partial groups block export. A cold group with all
fields set to None stays lazy.

The engine provider transfers idle, synchronous in-memory state only when
the driver supports reversible snapshots. The artifact can contain the
entire committed database, including sensitive data. Protect it accordingly.
The report records snapshot byte counts in `native_preflight.resource_snapshots`.
Externally supplied engines and active transactions cannot use this transfer.
Successful capture alone does not verify native initialization or serving.

The combined fixture remains a negative export test until its preflight
passes. Inspect the reported paths for unresolved imports, dynamic
execution, unowned weak references and opaque startup state.
Passing a standalone ASGI smoke test does not establish combined-app parity.
