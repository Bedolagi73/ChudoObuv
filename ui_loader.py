from pathlib import Path

from PySide6.QtUiTools import QUiLoader


class _FormLoader(QUiLoader):
    def __init__(self, root):
        super().__init__()
        self.root = root

    def createWidget(self, class_name, parent=None, name=''):
        if parent is None:
            self.root.setObjectName(name)
            return self.root
        return super().createWidget(class_name, parent, name)


def load_form(root, filename):
    """Load a Designer form directly into an existing window or widget."""
    return _FormLoader(root).load(str(Path(__file__).with_name(filename)))
