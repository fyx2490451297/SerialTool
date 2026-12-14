import asyncio
import ctypes
import logging
import sys

from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QApplication
from qasync import QEventLoop

from serialtool.ui.common.theme import ASSETS_DIR
from serialtool.ui.main_window import MainWindow


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if sys.platform == "win32":
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SerialTool.App")
    app = QApplication(sys.argv)
    app.setApplicationName("SerialTool")
    app.setOrganizationName("SerialTool")
    app.setWindowIcon(QIcon(str(ASSETS_DIR / "app-icon.ico")))
    app.setQuitOnLastWindowClosed(False)
    loop = QEventLoop(app)
    asyncio.set_event_loop(loop)
    window = MainWindow()
    window.show()
    with loop:
        loop.run_until_complete(window.finished.wait())


if __name__ == "__main__":
    main()
