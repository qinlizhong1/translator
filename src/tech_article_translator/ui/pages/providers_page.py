from PySide6.QtWidgets import QWidget


class ProvidersPage(QWidget):
    def __init__(self, service, bridge, parent=None):
        super().__init__(parent)
