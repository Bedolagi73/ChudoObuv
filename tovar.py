from pathlib import Path

from PySide6.QtWidgets import QWidget
from PySide6.QtGui import QPixmap
from PySide6.QtCore import Qt
from orders import format_price
from ui_loader import load_form

BASE_DIR = Path(__file__).resolve().parent


def load_photo(product, size):
    for directory in (BASE_DIR / 'import' / 'images', BASE_DIR / 'import'):
        photo = QPixmap(str(directory / (product.image or '')))
        if not photo.isNull():
            return photo.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                                Qt.TransformationMode.SmoothTransformation)
    return QPixmap()


class Tovar(QWidget):
    def __init__(self, tovar, price, parent=None):
        super().__init__(parent)
        self.tovar = tovar
        self.ui = load_form(self, 'tovar.ui')
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.ui.productCard.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)

        # заполняем поля формы
        self.ui.label_2.setText(f'{tovar.manufacturer.title} | {tovar.name}')
        # категория — через подкатегорию (новая связь в БД)
        self.ui.label_3.setText(f'Категория: {tovar.subcathegory.cathegory.title} / {tovar.subcathegory.title}')
        # количество — сумма остатков по всем размерам
        amount = sum(s.amount or 0 for s in tovar.stock)
        self.ui.productCard.setProperty('lowStock', amount <= 3)
        self.ui.label_4.setText(f'Количество на складе: {amount}')
        self.ui.label_5.setText(f'Состав: {tovar.composition}')
        self.ui.label_6.setText(format_price(price))

        # в БД хранится имя файла; фотографии лежат в import/images
        photo = load_photo(tovar, 100)
        if photo.isNull():
            self.ui.label.setText("Нет фото")
        else:
            self.ui.label.setPixmap(photo)
