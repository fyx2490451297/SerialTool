---
name: serial-core-invariants
description: Core invariants for SerialTool serial I/O, incremental decoding, log level detection, and timestamped TXT session logging. Use when editing src/serialtool/core/ or src/serialtool/services/ or adding serial/logging features.
---

# Serial Core & Logging Invariants (SerialTool)

## Architecture Boundaries
- `src/serialtool/core/codec.py` — `DisplayDecoder`, HEX parsing/formatting, `visible_controls()`, line endings. Pure Python (no Qt).
- `src/serialtool/core/log_levels.py` — Line-head log level detection (`WARN`, `ERROR`, `CRITICAL`, `INFO`, `DEBUG/TRACE`). Pure Python.
- `src/serialtool/services/journal.py` — `SessionJournal` asynchronous UTF-8 `.txt` UART logger.
- `src/serialtool/services/serial_service.py` — `SerialService` managing async port lifecycle, TX/RX, and journal coordination.

Keep `core/` free of PyQt6 imports so unit tests stay fast and headless.

## Non-Negotiable Behavioral Invariants
1. **Incremental Decoding Across Chunks**: Both screen text display and `SessionJournal` use `DisplayDecoder` (one stream per direction `RX`/`TX` in journal). Multi-byte UTF-8 / GB18030 sequences split across serial reads must decode cleanly without mojibake.
2. **Line & Direction Semantics**:
   - `CR`, `LF`, and `CRLF` normalize to line breaks.
   - Control characters other than newline and tab render as `\xNN` via `visible_controls()`.
   - Switching between `RX` and `TX` (or system messages on screen) starts a new line with its own timestamp prefix; consecutive chunks in the same direction without a newline stay on the same line.
3. **Timestamped TXT Session Log**:
   - Format is UTF-8 `.txt` (`session_<timestamp>_<id>.txt`) with header (start time + port config) and `[ISO-timestamp] RX/TX  <text>` lines — not JSONL and not raw binary backup.
   - Recording is **off by default on every app launch** (never auto-restored to on).
   - Toggling recording on mid-session starts logging future traffic immediately without backfilling previously displayed data.
   - Stopping recording flushes partial decoder characters, completes any trailing newline, calls `fsync`, and closes the file; re-enabling starts a new file.
   - Display controls (HEX/Text mode, timestamps toggle, pause, clear) never affect what `SessionJournal` writes.
4. **Safety & Error Handling**:
   - No automatic reconnect, no automatic resend, and no silent retry on write timeout (bytes may have partially reached the device).
   - If journal creation fails before connect, abort connect; if toggling on mid-session fails, keep serial connected and revert checkbox to off; if a write fails during active recording, notify and disconnect.

## Verification
After any change in `core/` or `services/`, run:
```powershell
python test.py
```
Add focused unit tests in `tests/test_codec.py`, `tests/test_journal.py`, `tests/test_log_levels.py`, or `tests/test_serial_service.py` for any new behavior or edge case.
