from PyQt6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat, QTextDocument

from serialtool.core.log_levels import detect_log_level
from serialtool.ui.common.theme import LOG_LEVEL_COLORS


class LogHighlighter(QSyntaxHighlighter):
    def __init__(self, document: QTextDocument, colors: dict[str, str] | None = None) -> None:
        super().__init__(document)
        self._formats: dict[str, QTextCharFormat] = {}
        self.set_colors(colors if colors is not None else LOG_LEVEL_COLORS, rehighlight=False)

    def set_colors(self, colors: dict[str, str], *, rehighlight: bool = True) -> None:
        self._formats.clear()
        for level, color in colors.items():
            char_format = QTextCharFormat()
            char_format.setForeground(QColor(color))
            if level == "CRITICAL":
                char_format.setFontWeight(QFont.Weight.Bold)
            self._formats[level] = char_format
        if rehighlight:
            self.rehighlight()

    def highlightBlock(self, text: str) -> None:
        level = detect_log_level(text)
        if level is not None:
            self.setFormat(0, self.currentBlock().length() - 1, self._formats[level])
