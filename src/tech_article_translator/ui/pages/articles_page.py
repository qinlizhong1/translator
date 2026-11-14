from PySide6.QtWidgets import QWidget


class ArticlesPage(QWidget):
    def __init__(self, service, bridge, parent=None):
        super().__init__(parent)
