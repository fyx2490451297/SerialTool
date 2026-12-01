---
name: unit-testing
description: General-purpose unit testing workflow, design principles, edge-case coverage, determinism/isolation rules, and Python (pytest) + C/embedded host-test patterns. Use when writing, reviewing, or refactoring unit tests.
---

# Unit Testing Skill

## Core Principles
1. **Test Behavior, Not Implementation**: Assert on public inputs, return values, observable state changes, emitted events, and persisted outputs — never on private helper call counts or internal variable names.
2. **Every Test Must Catch a Real Regression**: Write focused tests that would **fail** without the feature or bug fix. Skip trivial getter/setter, constant-value, or framework-behavior tests.
3. **AAA Structure (Arrange → Act → Assert)**: Keep each test short, self-contained, and readable at a glance. Prefer one logical behavior per test function with a descriptive name (`test_<unit>_<scenario>_<expected>`).
4. **Deterministic & Isolated**:
   - No reliance on wall-clock sleeps, real network, real serial/hardware ports, global mutable state, or test execution order.
   - Use temporary directories, fake/stub boundaries, and injected clocks/transports; clean up handles and tasks on exit.
5. **Cover the Right Cases**:
   - Happy path (typical valid input)
   - Boundaries (empty, single item, max/min, chunk split mid-token/mid-character)
   - Error & recovery paths (invalid input, I/O failure, timeout, cleanup after failure)
   - State transitions (idempotency, toggle on/off/on, order of operations)

## Anti-Patterns to Avoid
- **Mocking the subject under test** or over-mocking internals so the test only proves the mock was called.
- **Restating production formulas** inside assertions (use explicit concrete expected values instead).
- **Silent broad catches** or weak assertions like `assert result is not None` when exact value/structure is known.
- **Adding new test dependencies** when the repository's existing runner and standard library suffice.

## Python (`pytest`) Patterns
- Match the repository's existing test layout and `pyproject.toml` config (e.g. `asyncio_mode = "auto"`, `tmp_path`, `monkeypatch`).
- Use `@pytest.mark.parametrize` for input/output tables (parsers, codecs, validators, regexes) instead of copy-pasted test functions.
- Prefer lightweight fakes (in-memory transport, fake clock, `tmp_path` files) over deep `unittest.mock.patch` chains.
- For async code, assert both normal completion and cancellation/cleanup paths; avoid arbitrary `asyncio.sleep()` delays unless waiting on an explicit event/queue.
- Assert exceptions with `pytest.raises(ExpectedError, match=...)`.

## C / Embedded Host-Test Patterns
- Separate pure logic (parsers, state machines, CRC, ring buffers, math) from register/HAL access via thin hardware abstraction headers so logic compiles and runs on the host.
- Use the project's existing C test harness (Unity, CppUTest, Catch2, or minimal assert runner) without altering target firmware build flags.
- Test integer width boundaries explicitly (`0`, `1`, `INT_MAX`, `UINT16_MAX`, wrap-around, buffer full/empty/wrap, null pointers, and malformed frames).
- Replace hardware peripherals/timers with link-time or header-level fakes that record outputs and inject fault conditions (timeout, bus error, partial read).

## Verification Workflow
1. For a bug fix, write the regression test first (or verify mentally/by run that it fails against the unfixed behavior).
2. Run the smallest targeted test command covering the changed file first (e.g. `pytest tests/test_foo.py -v`).
3. Once targeted tests pass, run the project's full check/test entry point (e.g. `python test.py`) to confirm zero regressions.
