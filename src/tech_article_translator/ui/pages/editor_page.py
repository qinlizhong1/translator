from PySide6.QtWidgets import QWidget


class EditorPage(QWidget):
    def __init__(self, service, bridge, parent=None):
        super().__init__(parent)
