"""Search the live terminal's bounded document without modifying the RX/TX stream."""

import re

from PyQt6.QtCore import QAbstractListModel, QRegularExpression, Qt, QTimer
from PyQt6.QtGui import QAction, QColor, QKeySequence, QTextBlockUserData, QTextCursor
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from serialtool.core.log_levels import detect_log_level

PREFIX = re.compile(r"^(?:\[\d\d:\d\d:\d\d\.\d{3}\] )?(RX|TX|SYS|ERR)  ")


class Bookmark(QTextBlockUserData):
    """Automatically discarded when Qt prunes the corresponding text block."""


class Results(QAbstractListModel):
    def __init__(self, theme):
        super().__init__()
        self.rows = []
        self.theme = theme

    def rowCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self.rows):
            return None
        block, text, level, marked = self.rows[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            prefix = "★ " if marked else "    "
            return prefix + text[:2048]
        if role == Qt.ItemDataRole.ForegroundRole and level in self.theme.log_level_colors:
            return QColor(self.theme.log_level_colors[level])
        return None

    def replace(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()


class LogInspector(QWidget):
    def __init__(self, window):
        super().__init__(window, Qt.WindowType.Window)
        self.terminal = window.terminal
        self.setWindowTitle("SerialTool · Find in monitor")
        self.resize(min(820, self.screen().availableSize().width() - 12), 460)
        self.model = Results(window._theme)
        layout = QVBoxLayout(self)
        search = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setPlaceholderText("Find in retained lines…")
        self.regex = QCheckBox("Regex")
        self.case = QCheckBox("Aa")
        self.case.setToolTip("Case sensitive")
        self.previous = QPushButton("Previous")
        self.next = QPushButton("Next")
        for widget in (self.query, self.regex, self.case, self.previous, self.next):
            search.addWidget(widget)
        layout.addLayout(search)
        filters = QHBoxLayout()
        self.direction = QComboBox()
        self.direction.addItems(["All directions", "RX", "TX", "SYS", "ERR"])
        self.level = QComboBox()
        self.level.addItems(
            ["All levels", "ERROR", "CRITICAL", "WARNING", "INFO", "DEBUG", "TRACE", "Other"]
        )
        self.marked = QCheckBox("Bookmarks only")
        self.mark = QPushButton("Toggle bookmark")
        self.reset = QPushButton("Reset")
        for widget in (self.direction, self.level, self.marked, self.mark, self.reset):
            filters.addWidget(widget)
        layout.addLayout(filters)
        self.list = QListView()
        self.list.setModel(self.model)
        self.list.setUniformItemSizes(True)
        self.list.setEditTriggers(QListView.EditTrigger.NoEditTriggers)
        self.list.setHorizontalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        layout.addWidget(self.list, 1)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.status.setObjectName("muted")
        layout.addWidget(self.status)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.refresh)
        self.terminal.textChanged.connect(self._changed)
        self.query.textChanged.connect(lambda: self.timer.start(150))
        self.query.returnPressed.connect(lambda: self.step(1))
        for box in (self.regex, self.case, self.marked):
            box.toggled.connect(self.refresh)
        for combo in (self.direction, self.level):
            combo.currentIndexChanged.connect(self.refresh)
        self.list.clicked.connect(self.jump)
        self.list.activated.connect(self.jump)
        self.previous.clicked.connect(lambda: self.step(-1))
        self.next.clicked.connect(lambda: self.step(1))
        self.mark.clicked.connect(self.bookmark)
        self.reset.clicked.connect(self.clear_filters)
        for shortcut, callback in (
            ("F3", lambda: self.step(1)),
            ("Shift+F3", lambda: self.step(-1)),
            ("Ctrl+B", self.bookmark),
            ("Esc", self.close),
        ):
            action = QAction(self)
            action.setShortcut(QKeySequence(shortcut))
            action.triggered.connect(callback)
            self.addAction(action)

    def _changed(self):
        if self.isVisible() and not self.timer.isActive():
            self.timer.start(350)

    def open_search(self):
        self.show()
        self.raise_()
        self.activateWindow()
        self.query.setFocus()
        self.query.selectAll()
        self.refresh()

    def clear_filters(self):
        self.query.clear()
        for box in (self.regex, self.case, self.marked):
            box.setChecked(False)
        self.direction.setCurrentIndex(0)
        self.level.setCurrentIndex(0)
        self.refresh()

    def current_block(self):
        row = self.list.currentIndex().row()
        if 0 <= row < len(self.model.rows):
            return self.model.rows[row][0]
        return None

    def refresh(self):
        self.timer.stop()
        current = self.current_block()
        rows = []
        errors = 0
        count = 0
        query = self.query.text()
        pattern = None
        issue = ""
        if self.regex.isChecked() and query:
            pattern = QRegularExpression("(*LIMIT_MATCH=100000)(*LIMIT_DEPTH=200)" + query)
            if not self.case.isChecked():
                pattern.setPatternOptions(QRegularExpression.PatternOption.CaseInsensitiveOption)
            if not pattern.isValid():
                issue = f"Invalid regex · {pattern.errorString()}"
        elif not self.case.isChecked():
            query = query.casefold()
        direction = self.direction.currentText() if self.direction.currentIndex() else ""
        level = self.level.currentText() if self.level.currentIndex() else ""
        block = self.terminal.document().firstBlock()
        selected = -1
        while block.isValid() and not issue:
            text = block.text()
            if text:
                count += 1
                match = PREFIX.match(text)
                kind = match.group(1) if match else ""
                severity = "ERROR" if kind == "ERR" else detect_log_level(text) or "Other"
                errors += int(severity in ("ERROR", "CRITICAL"))
                marked = isinstance(block.userData(), Bookmark)
                if (
                    (not direction or direction == kind)
                    and (not level or level == severity)
                    and (not self.marked.isChecked() or marked)
                ):
                    if pattern is not None:
                        result = pattern.match(text)
                        if not result.isValid():
                            issue = "Regex complexity limit exceeded · simplify the expression"
                        include = result.hasMatch()
                    else:
                        include = not query or query in (
                            text if self.case.isChecked() else text.casefold()
                        )
                    if include:
                        if block == current:
                            selected = len(rows)
                        rows.append((block, text, severity, marked))
            block = block.next()
        scrollbar = self.list.verticalScrollBar()
        pos = scrollbar.value()
        follow = pos == scrollbar.maximum() and selected < 0
        self.model.replace([] if issue else rows)
        if selected >= 0 and not issue:
            self.list.setCurrentIndex(self.model.index(selected))
        if follow:
            self.list.scrollToBottom()
        else:
            scrollbar.setValue(pos)
        self.status.setText(
            issue
            or f"{len(rows)} / {count} lines · Errors (all): {errors} · "
            "Click to locate · F3 / Shift+F3 · Ctrl+B bookmark"
        )
        for button in (self.next, self.previous, self.mark):
            button.setEnabled(bool(self.model.rows))

    def jump(self, index):
        if not index.isValid() or not 0 <= index.row() < len(self.model.rows):
            return
        block = self.model.rows[index.row()][0]
        if not block.isValid():
            self.refresh()
            return
        cursor = QTextCursor(block)
        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
        self.terminal.setTextCursor(cursor)
        self.terminal.centerCursor()

    def step(self, delta):
        if self.timer.isActive():
            self.refresh()
        if self.model.rows:
            current = self.list.currentIndex().row()
            row = (
                (current + delta) % len(self.model.rows)
                if current >= 0
                else (0 if delta > 0 else len(self.model.rows) - 1)
            )
            index = self.model.index(row)
            self.list.setCurrentIndex(index)
            self.jump(index)

    def bookmark(self):
        block = self.current_block()
        if block is None and self.model.rows:
            self.step(1)
            block = self.current_block()
        if block is not None:
            self.toggle_block(block)

    def toggle_block(self, block):
        if block.isValid() and block.text():
            block.setUserData(None if isinstance(block.userData(), Bookmark) else Bookmark())
            self.refresh()
