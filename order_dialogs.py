from datetime import date

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QDialog, QHeaderView, QListWidgetItem, QMessageBox, QTableWidgetItem
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from auth import find_user, is_customer
from models import Product, Size, Stock, User
from orders import OrderError, PricesChanged, add_to_cart, format_price, get_prices, save_order
from tovar import load_photo
from ui_loader import load_form


class LoginDialog(QDialog):
    def __init__(self, database, parent=None):
        super().__init__(parent)
        self.database = database
        self.user = None
        load_form(self, 'login.ui')
        self.submit.clicked.connect(self.sign_in)
        self.login.setFocus()

    def sign_in(self):
        login = self.login.text().strip()
        if not login:
            self.message.setText('Введите логин.')
            self.login.setFocus()
            return
        try:
            user = find_user(self.database, login)
        except SQLAlchemyError:
            self.message.setText('Не удалось выполнить вход. Проверьте подключение к базе.')
            return
        if user is None:
            self.message.setText('Не удалось найти пользователя по этому логину.')
            self.login.setFocus()
            return
        self.user = user
        self.accept()


def size_order(title):
    try:
        return 0, float(title.replace(',', '.'))
    except ValueError:
        return 1, title.casefold()


class Info(QDialog):
    add = Signal(Product, Size, int)
    missing = Signal()

    def __init__(self, database, cart, parent=None):
        super().__init__(parent)
        self.database = database
        self.cart = cart
        self.user = None
        self.can_order = False
        load_form(self, 'product_info.ui')
        self.addProduct.clicked.connect(self.add_tovar)
        self.sizeComboBox.currentIndexChanged.connect(self.change_amount)

    def show_info(self, product_id, user, *, allow_order=True):
        try:
            with Session(self.database) as db:
                current = db.get(Product, product_id)
                if current is not None:
                    prices = get_prices(db, {current.id: current.price}, date.today())
        except SQLAlchemyError:
            QMessageBox.warning(self.parentWidget(), 'Карточка товара', 'Не удалось загрузить товар.')
            return
        if current is None:
            QMessageBox.information(self.parentWidget(), 'Карточка товара', 'Товар больше недоступен.')
            self.missing.emit()
            return
        self.tovar = current
        self.user = user
        self.can_order = user is not None and allow_order
        self.price = prices[current.id]
        self.fill()
        self.exec()

    def fill(self):
        tovar = self.tovar
        self.productPhoto.setAccessibleName(f'Изображение товара: {tovar.name}')
        photo = load_photo(tovar, self.productPhoto.width())
        if photo.isNull():
            self.productPhoto.setText('Нет фото')
        else:
            self.productPhoto.setPixmap(photo)

        category = tovar.subcathegory
        self.productName.setText(tovar.name)
        self.manufacturer.setText(tovar.manufacturer.title)
        self.category.setText(f'{category.cathegory.title} / {category.title}')
        self.priceValue.setText(format_price(self.price))
        self.composition.setText(tovar.composition or '—')
        self.description.setText(tovar.description or '—')
        self.fill_sizes()

    def fill_sizes(self):
        sizes = {}
        stock = {}
        for row in self.tovar.stock:
            sizes[row.size_id] = row.size
            stock[row.size_id] = stock.get(row.size_id, 0) + max(row.amount, 0)

        sizes = sorted(sizes.values(), key=lambda size: size_order(size.title))
        titles = [size.title for size in sizes]
        self.sizeRange.setText(', '.join(titles) or '—')

        self.sizeComboBox.clear()
        self.sizeComboBox.addItem('Выберите размер')
        self.available = {}
        for size in sizes:
            amount = stock[size.id]
            added = self.cart.get((self.tovar.id, size.id))
            if added is not None:
                amount -= added.quantity
            if amount > 0:
                self.available[size.id] = amount
                self.sizeComboBox.addItem(size.title, size)

        has_sizes = self.sizeComboBox.count() > 1
        can_order = self.can_order and has_sizes
        self.sizeComboBox.setEnabled(can_order)
        self.quantity.setValue(1)
        self.change_amount()
        self.notice.setVisible(not can_order)
        if self.user is None:
            self.notice.setText('Войдите, чтобы добавить товар в заказ.')
        elif not self.can_order:
            self.notice.setText('Для оформления откройте «Заказы».')
        elif any(stock.values()):
            self.notice.setText('Доступные пары уже добавлены в заказ.')
        else:
            self.notice.setText('Нет размеров в наличии.')
        if can_order:
            self.sizeComboBox.setFocus()

    def change_amount(self):
        size = self.sizeComboBox.currentData()
        chosen = self.can_order and size is not None
        self.quantity.setRange(0, self.available[size.id] if chosen else 1)
        self.quantity.setEnabled(chosen)
        self.addProduct.setEnabled(chosen)

    def add_tovar(self):
        size = self.sizeComboBox.currentData()
        if not self.can_order or size is None:
            return
        amount = self.quantity.value()
        if amount <= 0:
            QMessageBox.warning(self, 'Количество товара', 'Введите количество товара!')
            return

        try:
            with Session(self.database) as db:
                stock = db.scalar(select(func.sum(Stock.amount)).where(
                    Stock.product_id == self.tovar.id, Stock.size_id == size.id, Stock.amount > 0,
                )) or 0
        except SQLAlchemyError:
            QMessageBox.warning(self, 'Количество товара', 'Не удалось проверить остаток на складе.')
            return

        added = self.cart.get((self.tovar.id, size.id))
        available = max(stock - (added.quantity if added is not None else 0), 0)
        if amount > available:
            QMessageBox.warning(self, 'Количество товара', f'Максимально доступно для заказа: {available}')
            return

        self.add.emit(self.tovar, size, amount)
        self.accept()


class CartDialog(QDialog):
    changed = Signal()

    def __init__(self, database, user_id, cart, parent=None):
        super().__init__(parent)
        self.database = database
        self.user_id = user_id
        self.cart = cart
        self.order = None
        load_form(self, 'cart.ui')
        self.catalogControls.hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.removeItem.clicked.connect(self.remove_item)
        self.confirm.clicked.connect(self.save)
        self.table.itemSelectionChanged.connect(self.update_remove)
        self.fill()

    def fill(self):
        self.keys = list(self.cart)
        self.table.clearContents()
        self.table.setRowCount(len(self.keys))
        for row, key in enumerate(self.keys):
            line = self.cart[key]
            cells = (line.product_name, line.size, str(line.quantity),
                     format_price(line.unit_price), format_price(line.total))
            for column, value in enumerate(cells):
                self.table.setItem(row, column, QTableWidgetItem(value))
        self.table.resizeRowsToContents()
        self.total.setText(f'Итого: {format_price(sum(line.total for line in self.cart.values()))}')
        self.confirm.setEnabled(bool(self.cart))
        self.update_remove()

    def update_remove(self):
        self.removeItem.setEnabled(bool(self.table.selectedItems()))

    def remove_item(self):
        selected = self.table.selectedIndexes()
        if selected:
            del self.cart[self.keys[selected[0].row()]]
            self.message.clear()
            self.fill()
            self.changed.emit()

    def save(self):
        try:
            self.order = save_order(self.database, self.user_id, self.cart)
        except PricesChanged as error:
            for item in self.cart.values():
                item.unit_price = error.prices[item.product_id]
            self.fill()
            self.message.setText(str(error))
        except OrderError as error:
            self.message.setText(str(error))
        except SQLAlchemyError:
            self.message.setText('Не удалось сохранить заказ. Проверьте подключение к базе.')
        else:
            self.accept()


class NewOrderDialog(CartDialog):
    def __init__(self, database, user, parent=None):
        super().__init__(database, None, {}, parent)
        self.user = user
        self.setWindowTitle(self.property('newOrderTitle'))
        self.resize(self.property('newOrderSize'))
        self.cancel.setText(self.cancel.property('newOrderText'))
        self.catalogControls.show()

        with Session(database) as db:
            for customer in db.query(User).order_by(User.surname, User.name, User.id):
                if is_customer(customer):
                    self.customer.addItem(str(customer), customer.id)
            self.products = db.execute(select(Product.id, Product.name).order_by(Product.name, Product.id)).all()

        self.info = Info(database, self.cart, self)
        self.info.add.connect(self.add_product)
        self.search.textChanged.connect(self.filter_catalog)
        self.catalog.currentItemChanged.connect(self.update_product_button)
        self.catalog.itemActivated.connect(self.show_product)
        self.openProduct.clicked.connect(self.show_product)
        self.filter_catalog()

    def filter_catalog(self):
        search = self.search.text().strip().casefold()
        self.catalog.clear()
        for product_id, name in self.products:
            if search in name.casefold():
                item = QListWidgetItem(name, self.catalog)
                item.setData(Qt.ItemDataRole.UserRole, product_id)
        self.catalog.setCurrentRow(0)
        self.update_product_button()

    def update_product_button(self):
        self.openProduct.setEnabled(self.catalog.currentItem() is not None)

    def show_product(self):
        item = self.catalog.currentItem()
        if item is not None:
            self.info.show_info(item.data(Qt.ItemDataRole.UserRole), self.user)

    def add_product(self, product, size, quantity):
        add_to_cart(self.cart, product, size, quantity, self.info.price)
        self.message.clear()
        self.fill()

    def save(self):
        self.user_id = self.customer.currentData()
        if self.user_id is None:
            self.message.setText('Выберите клиента.')
            self.customer.setFocus()
            return
        super().save()
