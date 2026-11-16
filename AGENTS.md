# Repository Agent Instructions

## Scope

* Treat the repository root as the absolute write boundary.
* Never create, modify, move, or delete anything outside the repository.
* Keep changes focused on the requested task. Do not modify unrelated files or code.
* Always notify the human that you have read this file and understand the requests before working.

## Version control

* Commit and push completed work at important checkpoints, using clear commit messages.

## Token savings

* Your job is to minimise cost to the human.

## Code style

* Write concise, direct, readable code.
* Avoid unnecessary abstractions, wrappers, helper functions, configuration, comments, and boilerplate.
* Do not add functionality that was not requested unless you have asked for approval first.
* Every new or modified Python function, method, and class must have:

  * Complete parameter and return type hints.
  * A concise docstring describing its purpose.
  
* Do not retrofit unrelated code solely to add type hints or docstrings.

## Logging and output

* Do not add logging, `print()` calls, progress output, success messages, or other stdout/stderr output unless essential to the requested behaviour.
* Never add routine debug, informational, tracing, or progress logging unless you have asked for approval first.
* Prefer exceptions and return values over logging errors.
* Do not change unrelated existing logging.
* Keep essential messages short and emit them only once.

## Code execution

* Never execute project code.
* Do not run Smokescreen, smoke tests, tests, scripts, notebooks, applications, builds, linters, formatters, type checkers, benchmarks, or package-manager commands.
* Do not install or update dependencies.
* Read-only inspection commands such as file searches, `git status`, and `git diff` are permitted.

## Tests

* Before creating or modifying any test, ask: “Would you like me to add or update tests for this change?”
* Wait for explicit confirmation before writing tests.
* Do not create test scaffolding speculatively.
* Even when authorised to write tests, do not run them unless the user explicitly overrides the code-execution restriction.

## Markdown and documentation

* Keep README and Markdown changes concise and task-focused.
* Preserve the existing structure and tone where practical.
* Do not add lengthy introductions, tutorials, duplicated information, verbose examples, or unnecessary sections.
* Document only information needed to understand or use the relevant change.
