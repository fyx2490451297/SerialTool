from PyQt6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat, QTextDocument

from serialtool.core.log_levels import detect_log_level
from serialtool.ui.theme import LOG_LEVEL_COLORS


class LogHighlighter(QSyntaxHighlighter):
    def __init__(self, document: QTextDocument) -> None:
        super().__init__(document)
        self._formats: dict[str, QTextCharFormat] = {}
        for level, color in LOG_LEVEL_COLORS.items():
            char_format = QTextCharFormat()
            char_format.setForeground(QColor(color))
            if level == "CRITICAL":
                char_format.setFontWeight(QFont.Weight.Bold)
            self._formats[level] = char_format

    def highlightBlock(self, text: str) -> None:
        level = detect_log_level(text)
        if level is not None:
            self.setFormat(0, self.currentBlock().length() - 1, self._formats[level])
