---
name: pyqt-ui-iteration
description: SerialTool PyQt6 UI, Light/Dark theme, SVG icon tinting, layout geometry invariants, and offscreen screenshot verification. Use when modifying MainWindow, theme.py, log_highlighter.py, UI assets, or layout/styling.
---

# PyQt6 UI Iteration (SerialTool)

## Key Files
- `src/serialtool/ui/common/theme.py` — `Theme` dataclass, `LIGHT_THEME`, `DARK_THEME`, `DEFAULT_THEME = "light"`, `get_theme()`, `load_tinted_icon()`.
- `src/serialtool/ui/main_window.py` — `MainWindow`, `_apply_theme()`, `_toggle_theme()`.
- `src/serialtool/ui/common/widgets.py` — `ElidedLabel`, `make_pill()`, `make_divider()`.
- `src/serialtool/ui/workspace.py` — `Workspace`, responsive layout for the connection, monitor and commands panels.
- `src/serialtool/ui/monitor/highlighter.py` — `LogHighlighter` with `set_colors(colors, rehighlight=True)`.
- `src/serialtool/ui/assets/*.svg` — Monochrome SVGs tinted at runtime + light/dark combobox chevrons.
- `tests/gui_smoke.py` — Offscreen Qt + qasync end-to-end UI smoke test.

## Required Invariants
1. **Dual-Theme Parity**: Any new color token or styled widget must be defined in both `LIGHT_THEME` and `DARK_THEME` in `theme.py`. Keep `LOG_LEVEL_COLORS` and `STYLESHEET` exports intact for compatibility.
2. **Dynamic Theme Switching**: Switching themes in `_apply_theme()` must re-apply QSS, re-tint all SVG icons via `load_tinted_icon()`, and call `self._log_highlighter.set_colors(...) in Terminal.apply_theme()` so existing log lines recolor immediately.
3. **Stable Pill Sizing**: Checkable `#pill` buttons (`Timestamps`, `Auto-scroll`, `Wrap`, `Pause`) must inherit `QAbstractButton` (`.isChecked()`, `.setChecked()`, `.toggled`) and must not change `font-weight` on `:checked` (prevents Qt text clipping).
4. **Sidebar Layout Geometry**: `tests/gui_smoke.py` checks `sidebar.contentsRect().contains(widget.geometry())` for `port_combo`, `flow_control`, `connect_button`, `recording_checkbox`, and `choose_directory_button`. Keep these widgets parented to `sidebar` (adding a `QGridLayout` directly to `sidebar`'s layout preserves parentage; wrapping in a child `QWidget` breaks `geometry()` coordinates).
5. **Sidebar Vertical Balance**: Keep `addStretch(1)` between the `Connection` section (`Connect` button) and the `Session log` divider so `Session log` anchors cleanly to the bottom of the sidebar.
6. **Asset Bundling**: Adding any new `.svg` in `src/serialtool/ui/assets/` is automatically picked up by `SerialTool.spec` and `pyproject.toml` (`ui/assets/*.svg`). Non-SVG assets require updating both files.

## Visual Verification (Offscreen Preview)
Always run `python test.py` after UI edits. To capture a visual screenshot without opening a window, run with `QT_QPA_PLATFORM=offscreen`, `qasync.QEventLoop` (required because `MainWindow.__init__` spawns an async port refresh), and load Windows fonts explicitly:

```python
import asyncio, os
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PyQt6.QtGui import QFont, QFontDatabase
from PyQt6.QtWidgets import QApplication
from qasync import QEventLoop
from serialtool.ui.main_window import MainWindow

app = QApplication([])
for font_path in (
    r"C:\Windows\Fonts\segoeui.ttf",
    r"C:\Windows\Fonts\segoeuib.ttf",
    r"C:\Windows\Fonts\consola.ttf",
):
    if os.path.exists(font_path):
        QFontDatabase.addApplicationFont(font_path)
app.setFont(QFont("Segoe UI", 10))
loop = QEventLoop(app)
asyncio.set_event_loop(loop)

async def capture():
    win = MainWindow()
    win.resize(1120, 720)
    win._apply_theme("light")  # or "dark"
    win.show()
    await asyncio.sleep(0.15)
    win.grab().save("preview.png")
    win.close()

with loop:
    loop.run_until_complete(capture())
```
