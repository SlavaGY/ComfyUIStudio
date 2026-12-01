"""Standalone native window, also registered in Studio's tool list."""

import sys


def main():
    from PySide6.QtWidgets import QApplication

    from .window import create_window

    app = QApplication(sys.argv)
    window = create_window()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
