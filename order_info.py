from datetime import date
from pathlib import Path

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import QDialog, QHeaderView, QInputDialog, QMessageBox, QVBoxLayout
from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, joinedload, lazyload

from auth import can_edit_orders, is_customer
from models import Order, OrderItem, Product, User
from orders import OrderError, PricesChanged, add_to_cart, append_order_items, check_cart_prices, format_price


class OrderInfo(QDialog):
    def __init__(self, database, parent=None):
        super().__init__(parent)
        self.database = database
        self.can_edit = False
        self.additions = {}
        self.ui = QUiLoader().load(str(Path(__file__).with_name('order_info.ui')), self)
        self.setWindowTitle(self.ui.windowTitle())
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.resize(self.ui.size())

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.ui)

        self.ui.dateEdit.setDateRange(QDate(1, 1, 1), QDate(9999, 12, 31))
        self.model = QStandardItemModel(self)
        self.model.setHorizontalHeaderLabels(['ID', 'Название', 'Размер', 'Кол-во', 'Цена'])
        self.ui.tblTovars.setModel(self.model)
        self.ui.tblTovars.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.ui.btnAddProduct.clicked.connect(self.choose_product)
        self.ui.btnBack.clicked.connect(self.reject)
        self.ui.btnSave.setProperty('primary', True)
        self.ui.btnSave.clicked.connect(self.save)

    def show_window(self, order_id, user):
        self.editor = user
        self.can_edit = can_edit_orders(user)
        try:
            with Session(self.database) as db:
                order = db.get(Order, order_id, options=(lazyload('*'), joinedload(Order.user)))
                users = []
                if order is not None:
                    items = db.scalars(
                        select(OrderItem).options(lazyload('*'), joinedload(OrderItem.product),
                                                  joinedload(OrderItem.size))
                        .where(OrderItem.order_id == order_id).order_by(OrderItem.id)
                    ).all()
                    if self.can_edit:
                        users = db.scalars(
                            select(User).options(lazyload('*'), joinedload(User.role))
                            .order_by(User.surname, User.name, User.id)
                        ).all()
        except SQLAlchemyError:
            QMessageBox.warning(self.parentWidget(), 'Заказ', 'Не удалось загрузить карточку заказа.')
            return
        if order is None:
            QMessageBox.warning(self.parentWidget(), 'Заказ', 'Заказ уже удалён.')
            return

        self.order_id = order.id
        self.original_date = order.order_date
        self.original_user_id = order.user_id
        self.items = items
        self.additions.clear()
        self.ui.lblNum.setText(f'Заказ № {order.id}')
        self.ui.dateEdit.setDate(order.order_date)
        self.ui.dateEdit.setReadOnly(not self.can_edit)
        self.ui.cmbxUsers.clear()
        if self.can_edit:
            for customer in users:
                if is_customer(customer) or customer.id == order.user_id:
                    self.ui.cmbxUsers.addItem(f'{customer} ({customer.user_login})', customer.id)
            self.ui.cmbxUsers.setCurrentIndex(self.ui.cmbxUsers.findData(order.user_id))
        else:
            self.ui.cmbxUsers.addItem(str(order.user), order.user_id)
        self.ui.cmbxUsers.setEnabled(self.can_edit)
        self.ui.btnAddProduct.setVisible(self.can_edit)
        self.ui.btnSave.setVisible(self.can_edit)
        self.ui.statusLabel.hide()
        self.fill_products()
        self.show()
        if self.can_edit:
            self.ui.dateEdit.setFocus()

    def fill_products(self):
        groups = {}
        for item in self.items:
            key = item.product_id, item.size_id, item.price
            groups.setdefault(key, []).append(item)

        rows = []
        for group in groups.values():
            item = group[0]
            rows.append((item.id, item.product.name, item.size.title, len(group), item.price))
        for item in self.additions.values():
            rows.append(('—', item.product_name, item.size, item.quantity, item.unit_price))

        self.model.removeRows(0, self.model.rowCount())
        for item_id, name, size, quantity, price in rows:
            self.model.appendRow([QStandardItem(value) for value in (
                str(item_id), name, size, str(quantity), format_price(price),
            )])

    def choose_product(self):
        from order_dialogs import Info

        if not self.can_edit:
            return
        try:
            with Session(self.database) as db:
                products = db.execute(select(Product.id, Product.name).order_by(Product.name, Product.id)).all()
        except SQLAlchemyError:
            self.show_error('Не удалось загрузить список товаров.')
            return
        if not products:
            self.show_error('В каталоге пока нет товаров.')
            return

        choices = {f'{name} (№ {product_id})': product_id for product_id, name in products}
        choice, accepted = QInputDialog.getItem(self, 'Добавить товар', 'Товар', list(choices), 0, False)
        if accepted:
            info = Info(self.database, self.additions, self)
            info.add.connect(lambda product, size, quantity: self.add_product(product, size, quantity, info.price))
            info.show_info(choices[choice], self.editor)
            info.deleteLater()

    def add_product(self, product, size, quantity, price):
        add_to_cart(self.additions, product, size, quantity, price)
        self.ui.statusLabel.hide()
        self.fill_products()

    def save(self):
        if not self.can_edit:
            return

        order_date = self.ui.dateEdit.date().toPython()
        user_id = self.ui.cmbxUsers.currentData()
        if user_id is None:
            self.show_error('Выберите пользователя.')
            self.ui.cmbxUsers.setFocus()
            return

        try:
            with Session(self.database) as db, db.begin():
                if user_id != self.original_user_id and not is_customer(db.get(User, user_id)):
                    self.show_error('Клиент больше недоступен. Откройте карточку заново.')
                    return

                check_cart_prices(db, self.additions, date.today())
                result = db.execute(update(Order).where(
                    Order.id == self.order_id,
                    Order.order_date == self.original_date,
                    Order.user_id == self.original_user_id,
                ).values(order_date=order_date, user_id=user_id))
                if result.rowcount != 1:
                    self.show_error('Заказ изменён или удалён. Откройте карточку заново.')
                    return
                if self.additions:
                    order = db.get(Order, self.order_id, options=(lazyload('*'),))
                    append_order_items(db, order, self.additions)
        except PricesChanged as error:
            for item in self.additions.values():
                item.unit_price = error.prices[item.product_id]
            self.fill_products()
            self.show_error(str(error))
            return
        except OrderError as error:
            self.show_error(str(error))
            return
        except SQLAlchemyError:
            self.show_error('Не удалось сохранить заказ. Попробуйте ещё раз.')
            return
        self.accept()

    def show_error(self, message):
        self.ui.statusLabel.setText(message)
        self.ui.statusLabel.show()
