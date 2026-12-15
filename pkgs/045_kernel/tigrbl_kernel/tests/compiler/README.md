# Whole-program compiler checks

Use a trusted application in its build environment. Both commands import the
target once to capture its constructed state. Neither command emits native code.

```sh
tigrbl discover --app myapp:app --report inventory.json
tigrbl analyze --app myapp:app --report analysis.json
```

`inventory.units` maps every captured code object to the functions sharing it.
An empty function list can indicate a nested definition that has not executed.
`inventory.stack_errors` records inconsistent stack depths across control-flow
edges. These checks cover the captured graph. Dynamic targets outside that
graph still require resolution.

Analysis also reports two independent checks.

- `object_link` describes the existing portable linker with only builtins declared.
  Its blockers include paths from roots. Native export has separate diagnostics.
- `source_coverage` compares code objects against freshly compiled local modules
  without executing those modules. A match says nothing about the availability
  of live state or the ability to compile that function to native code.

A successful command means the report was written. Check the report for issues.
Keep reports in the build environment because they contain implementation names.

## Backend experiment

Run on Linux/amd64 with CPython 3.13, a C compiler, Python headers and the
backend being tested. The probe uses Cython or Nuitka only at build time.

```sh
python backend_probe.py cython
python backend_probe.py nuitka
```

The probe extracts four functions from one constructed closure group, supplies
the captured integer to a compiled binder, then compares the result with the
original group in a fresh interpreter using `-I -S`. It exercises mutable cells,
keyword defaults, async iteration, callbacks and exceptions. The measurement
covers the extension file alone. The state is passed separately by the harness.
This is a feasibility experiment, not an artifact writer or general state linker.
