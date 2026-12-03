import sys
from datetime import date

from PySide6.QtWidgets import (QApplication, QDialog, QFrame, QHBoxLayout, QLabel,
                               QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout, QWidget)
from ui_form import Ui_Widget
from PySide6.QtGui import QFont, QIcon, QPixmap, QStandardItem, QStandardItemModel
from PySide6.QtCore import QSize, QSignalBlocker, Qt, QTimer
from sqlalchemy import or_
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError
from auth import can_manage_orders, is_customer
from models import engine, Product, Cathegory, Subcathegory, DatabaseConfigError, ENV_FILE, config_error
from order_dialogs import CartDialog, Info, LoginDialog
from orders import Orders, add_to_cart, get_prices
from tovar import BASE_DIR, Tovar

IMPORT_DIR = BASE_DIR / 'import'


def set_style(app):
    app.setStyle('Fusion')
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    app.setFont(QFont('Calibri', 11))
    app.setStyleSheet((BASE_DIR / 'style.qss').read_text(encoding='utf-8'))
    icon = IMPORT_DIR / 'Чудо Обувь.ico'
    if icon.is_file():
        app.setWindowIcon(QIcon(str(icon)))


class Widget(QWidget):
    def __init__(self, parent=None, *, user=None, on_product_selected=None):
        super().__init__(parent)
        self.ui = Ui_Widget()
        self.ui.setupUi(self)
        self.user = user
        self.on_product_selected = on_product_selected
        self.cart = {}
        self.info_window = None
        self.orders_window = None
        self.model = QStandardItemModel(self)
        self.ui.listOrder.setModel(self.model)
        self.make_buttons()
        self.ui.comboBox.addItem('Сортировка: по умолчанию', None)
        self.ui.comboBox.addItem('Цена: по возрастанию', 'asc')
        self.ui.comboBox.addItem('Цена: по убыванию', 'desc')
        self.ui.comboBox.setAccessibleName('Сортировка товаров по цене')
        self.ui.comboBox.setToolTip('Выберите порядок цены')
        self.ui.comboBox.currentIndexChanged.connect(self.load_tovars)
        # ищем после небольшой паузы, а не отправляем запрос на каждую букву
        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(300)
        self.search_timer.timeout.connect(self.load_tovars)
        self.ui.lineEdit.textChanged.connect(lambda _text: self.search_timer.start())
        if engine is None:
            raise DatabaseConfigError(config_error)

        self.ui.categoryComboBox.addItem('Все категории', None)
        with Session(engine) as db:
            categories = db.query(Cathegory).order_by(Cathegory.title, Cathegory.id).all()
            for category in categories:
                self.ui.categoryComboBox.addItem(category.title, category.id)
        self.ui.categoryComboBox.currentIndexChanged.connect(self.load_tovars)
        self.load_tovars(startup=True)

    def make_buttons(self):
        self.ui.gridLayout.removeWidget(self.ui.label)
        self.ui.gridLayout.removeItem(self.ui.horizontalSpacer)
        bar = QFrame()
        bar.setObjectName('catalogHeader')
        header = QHBoxLayout(bar)
        logo = QPixmap(str(IMPORT_DIR / 'logo.png'))
        if not logo.isNull():
            logo_label = QLabel()
            logo_label.setAccessibleName('Логотип Чудо Обувь')
            logo_label.setPixmap(logo.scaled(128, 56, Qt.AspectRatioMode.KeepAspectRatio,
                                             Qt.TransformationMode.SmoothTransformation))
            header.addWidget(logo_label)
        self.ui.label.setObjectName('catalogTitle')
        header.addWidget(self.ui.label)
        header.addStretch()
        self.account = QLabel()
        self.account.setTextFormat(Qt.TextFormat.PlainText)
        header.addWidget(self.account)
        self.login_button = QPushButton()
        self.login_button.clicked.connect(self.change_user)
        header.addWidget(self.login_button)
        self.cart_button = self.ui.cartButton
        self.cart_button.setProperty('primary', True)
        self.cart_button.clicked.connect(self.open_cart)
        self.ui.ordersButton.clicked.connect(self.show_orders)
        self.ui.gridLayout.addWidget(bar, 0, 0, 1, 2)

        self.open_button = QPushButton('Выбрать товар' if self.on_product_selected else 'Открыть товар')
        self.open_button.clicked.connect(self.show_selected)
        order_index = self.ui.controlsLayout.indexOf(self.ui.orderLabel)
        self.ui.controlsLayout.insertWidget(order_index, self.open_button)
        self.ui.controlsLayout.setStretchFactor(self.ui.listOrder, 1)
        self.ui.controlsLayout.addStretch()
        self.ui.listWidget.itemClicked.connect(self.showInfo)
        self.ui.listWidget.itemActivated.connect(self.showInfo)
        self.ui.listWidget.currentItemChanged.connect(self.update_buttons)
        self.update_buttons()

    def update_buttons(self):
        logged_in = self.user is not None
        selecting_product = self.on_product_selected is not None
        customer = not selecting_product and is_customer(self.user)
        self.account.setText(str(self.user) if logged_in else 'Гость')
        self.login_button.setText('Выйти' if logged_in else 'Войти')
        self.login_button.setVisible(not selecting_product)
        self.ui.controlsFrame.setEnabled(logged_in)
        self.cart_button.setText(f'Оформить заказ ({sum(line.quantity for line in self.cart.values())})')
        self.cart_button.setVisible(customer)
        self.ui.orderLabel.setVisible(customer)
        self.ui.listOrder.setVisible(customer)
        self.ui.ordersButton.setVisible(not selecting_product and can_manage_orders(self.user))
        self.open_button.setEnabled(self.ui.listWidget.currentItem() is not None)

    def change_user(self):
        if self.user is not None:
            if self.cart:
                answer = QMessageBox.question(
                    self, 'Выход', 'При выходе текущий заказ будет очищен. Выйти?',
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return
            self.user = None
            self.cart.clear()
            with QSignalBlocker(self.ui.comboBox), QSignalBlocker(self.ui.categoryComboBox), QSignalBlocker(self.ui.lineEdit):
                self.ui.comboBox.setCurrentIndex(0)
                self.ui.categoryComboBox.setCurrentIndex(0)
                self.ui.lineEdit.clear()
            self.load_tovars()
        else:
            dialog = LoginDialog(engine, self)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self.user = dialog.user
            dialog.deleteLater()
        self.load_order()

    def show_selected(self):
        self.show_info(self.ui.listWidget.currentItem())

    def show_info(self, item):
        if item is None:
            return
        tovar = self.ui.listWidget.itemWidget(item)
        if tovar is None:
            return
        if self.on_product_selected is not None:
            self.on_product_selected(tovar.tovar, item.data(Qt.ItemDataRole.UserRole))
            return
        # Окно создаём при первом открытии карточки.
        if self.info_window is None:
            self.info_window = Info(engine, self.cart, self)
            self.info_window.add.connect(self.add_tovar)
            self.info_window.missing.connect(self.load_tovars)
        self.info_window.show_info(tovar.tovar.id, self.user, allow_order=is_customer(self.user))

    showInfo = show_info

    def add_tovar(self, tovar, size, amount):
        if is_customer(self.user):
            add_to_cart(self.cart, tovar, size, amount, self.info_window.price)
            self.load_order()

    def load_order(self):
        self.model.clear()
        for line in self.cart.values():
            text = f'{line.product_name}\nРазмер {line.size} · Пар: {line.quantity}'
            item = QStandardItem(text)
            item.setToolTip(text)
            item.setData(line, Qt.ItemDataRole.UserRole)
            self.model.appendRow(item)
        self.update_buttons()

    def open_cart(self):
        if not is_customer(self.user):
            return
        dialog = CartDialog(engine, self.user.id, self.cart, self)
        dialog.changed.connect(self.load_order)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        order = dialog.order
        dialog.deleteLater()
        if accepted:
            order_id, order_date = order
            self.cart.clear()
            self.load_order()
            self.load_tovars()
            QMessageBox.information(self, 'Заказ оформлен', f'Заказ №{order_id} от {order_date:%d.%m.%Y}')

    def show_orders(self):
        if not can_manage_orders(self.user):
            return
        if self.orders_window is None:
            self.orders_window = Orders(engine, self.user, self, product_picker=self.select_order_product)
            self.orders_window.setWindowModality(Qt.WindowModality.WindowModal)
            self.orders_window.finished.connect(self.orders_closed)
        else:
            self.orders_window.user = self.user
            self.orders_window.load_orders()
        self.orders_window.show()

    def select_order_product(self, parent):
        dialog = QDialog(parent)
        try:
            selected = None

            def select_product(product, price):
                nonlocal selected
                selected = product, price
                dialog.accept()

            catalog = Widget(dialog, user=self.user, on_product_selected=select_product)
            dialog.setWindowTitle('Выбор товара для заказа')
            dialog.resize(catalog.size())
            layout = QVBoxLayout(dialog)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.addWidget(catalog)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                return selected
        finally:
            dialog.deleteLater()

    def orders_closed(self):
        if self.orders_window.changed:
            self.orders_window.changed = False
            self.load_tovars()

    def load_tovars(self, *, startup=False):
        self.search_timer.stop()
        try:
            with Session(engine) as db:
                query = db.query(Product)
                category_id = self.ui.categoryComboBox.currentData()
                if category_id is not None:
                    query = query.join(Product.subcathegory).filter(
                        Subcathegory.cathegory_id == category_id
                    )
                search = self.ui.lineEdit.text().strip()
                if search:
                    query = query.filter(or_(
                        Product.name.icontains(search, autoescape=True),
                        Product.description.icontains(search, autoescape=True),
                    ))
                products = query.order_by(Product.id).all()
                base_prices = {product.id: product.price for product in products}
                prices = get_prices(db, base_prices, date.today())
        except SQLAlchemyError:
            if startup:
                raise
            QMessageBox.warning(self, 'Каталог', 'Не удалось обновить список товаров.')
            return
        sort = self.ui.comboBox.currentData()
        if sort:
            products.sort(key=lambda product: prices[product.id], reverse=sort == 'desc')
        self.ui.listWidget.clear()
        for product in products:
            item = QListWidgetItem(self.ui.listWidget)
            item.setSizeHint(QSize(0, 125))
            price = prices[product.id]
            item.setData(Qt.ItemDataRole.UserRole, price)
            self.ui.listWidget.setItemWidget(item, Tovar(product, price))


if __name__ == "__main__":
    app = QApplication(sys.argv)
    set_style(app)
    try:
        widget = Widget()
    except (DatabaseConfigError, SQLAlchemyError) as error:
        message = str(error) if isinstance(error, DatabaseConfigError) else (
            'Не удалось подключиться к PostgreSQL. Проверьте сервер, порт, имя базы, '
            'логин и пароль в DATABASE_URL. Убедитесь, что сервер доступен.'
        )
        QMessageBox.critical(None, 'Подключение к базе данных', f'{message}\n\nФайл настройки: {ENV_FILE}')
        sys.exit(1)
    widget.show()
    sys.exit(app.exec())
