# GitHub Actions

- Use workflows for repeatable, reusable, modular operations shared across packages or repositories. Reuse existing validation and release workflows. Share recurring orchestration through reusable workflows or composite actions with stable inputs.
- Keep release jobs organized around preparation, validation, and publication. Preparation handles version changes. Validation invokes the shared pytest jobs before publication.
- Support both isolated package testing and monorepo-wide testing. For package testing, install the selected package and its declared dependencies with uv and run pytest against its test directory. For monorepo testing, install the workspace with uv and run pytest from the repository root.
- Keep YAML focused on triggers, permissions, inputs, environments, services, and command invocation. Use pytest discovery, paths, or registered markers to select tests. Keep fixtures and assertions in the repository test suites.
- Run ad hoc test bundles through the existing validation workflow with a pytest selector, or run the same selection locally. Avoid dedicated workflow files, permanent jobs, and hard-coded file lists for one change.
