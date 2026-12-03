from collections import Counter
from dataclasses import replace
from datetime import date
from pathlib import Path

from PySide6.QtCore import QPersistentModelIndex
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import QDialog, QHeaderView, QMessageBox
from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, joinedload, lazyload

from auth import can_edit_orders, is_customer
from models import Order, OrderItem, Product, Stock, User
from order_dialogs import size_order
from orders import CartItem, OrderError, PricesChanged, check_cart_prices, format_price, update_order_items
from ui_loader import load_form


FORM_DIR = Path(__file__).resolve().parent


class OrderInfo(QDialog):
    def __init__(self, database, parent=None, *, product_picker):
        super().__init__(parent)
        self.database = database
        self.product_picker = product_picker
        self.can_edit = False
        self.product_rows = []
        self.removed_rows = []
        self.editor_loader = QUiLoader(self)
        self.ui = load_form(self, 'order_info.ui')
        self.ui.dateEdit.setDateRange(date.min, date.max)
        self.model = QStandardItemModel(self)
        self.model.setHorizontalHeaderLabels(self.ui.tblTovars.property('columnHeaders'))
        self.ui.tblTovars.setModel(self.model)
        self.remove_column = self.model.columnCount() - 1
        header = self.ui.tblTovars.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(self.remove_column, QHeaderView.ResizeMode.ResizeToContents)
        self.ui.btnAddProduct.clicked.connect(self.choose_product)
        self.ui.btnSave.clicked.connect(self.save)

    def show_window(self, order_id, user):
        self.can_edit = can_edit_orders(user)
        try:
            with Session(self.database) as db:
                order = db.get(Order, order_id, options=(lazyload('*'), joinedload(Order.user)))
                users = []
                if order is not None:
                    items = db.scalars(
                        select(OrderItem).options(
                            lazyload('*'), joinedload(OrderItem.size),
                            joinedload(OrderItem.product).selectinload(Product.stock).joinedload(Stock.size),
                        )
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
        self.ui.tblTovars.setColumnHidden(self.remove_column, not self.can_edit)
        self.ui.statusLabel.hide()
        self.fill_products(items)
        self.show()
        if self.can_edit:
            self.ui.dateEdit.setFocus()

    def fill_products(self, items):
        self.model.removeRows(0, self.model.rowCount())
        self.product_rows.clear()
        self.removed_rows.clear()
        self.ordered_sizes = {}
        self.reserved = Counter()
        groups = {}
        for item in items:
            self.ordered_sizes.setdefault(item.product_id, {})[item.size_id] = item.size.title
            self.reserved[item.product_id, item.size_id] += 1
            key = item.product_id, item.size_id, item.price
            groups.setdefault(key, []).append(item)

        for group in groups.values():
            item = group[0]
            line = CartItem(item.product_id, item.size_id, item.product.name, item.size.title, item.price, len(group))
            self.append_product_row(group, item.product, line)

    def append_product_row(self, items, product, line):
        table = self.ui.tblTovars
        row = self.model.rowCount()
        self.product_rows.append((items, line))
        size_cell = QStandardItem(line.size)
        quantity_cell = QStandardItem(str(line.quantity))
        self.model.appendRow([
            QStandardItem(str(items[0].id) if items else '—'), QStandardItem(line.product_name),
            size_cell, quantity_cell, QStandardItem(format_price(line.unit_price)),
        ])

        sizes = self.ordered_sizes.get(line.product_id, {}).copy()
        sizes[line.size_id] = line.size
        available = Counter({size_id: self.reserved[line.product_id, size_id] for size_id in sizes})
        for stock in product.stock:
            if stock.amount > 0:
                sizes[stock.size_id] = stock.size.title
                available[stock.size_id] += stock.amount

        row_form = self.editor_loader.load(str(FORM_DIR / 'order_item_editors.ui'), table)
        size_box = row_form.sizeComboBox
        size_box.setAccessibleName(f'Размер товара «{line.product_name}»')
        for size_id, title in sorted(sizes.items(), key=lambda entry: (size_order(entry[1]), entry[0])):
            size_box.addItem(title, size_id)
        size_box.setCurrentIndex(size_box.findData(line.size_id))
        size_box.setEnabled(self.can_edit)

        quantity_box = row_form.quantitySpinBox
        quantity_box.setAccessibleName(f'Количество товара «{line.product_name}»')
        quantity_box.setMaximum(max(line.quantity, min(max(available.values()), 2_147_483_647)))
        quantity_box.setValue(line.quantity)
        quantity_box.setReadOnly(not self.can_edit)

        def change_size(index):
            line.size_id = size_box.itemData(index)
            line.size = size_box.itemText(index)
            size_cell.setText(line.size)

        def change_quantity(value):
            line.quantity = value
            quantity_cell.setText(str(value))

        size_box.currentIndexChanged.connect(change_size)
        quantity_box.valueChanged.connect(change_quantity)
        controls = [(2, size_box), (3, quantity_box)]
        if self.can_edit:
            remove_button = row_form.removeButton
            remove_button.setAccessibleName(f'Удалить товар «{line.product_name}», размер {line.size}')
            size_box.currentTextChanged.connect(lambda title: remove_button.setAccessibleName(
                f'Удалить товар «{line.product_name}», размер {title}'
            ))
            index = QPersistentModelIndex(self.model.index(row, self.remove_column))
            remove_button.clicked.connect(lambda: self.remove_product_row(index))
            controls.append((self.remove_column, remove_button))

        for column, control in controls:
            table.setIndexWidget(self.model.index(row, column), control)
        # После вставки виджетами владеет таблица.
        row_form.deleteLater()
        row_height = max(control.sizeHint().height() for _, control in controls) + 1
        table.setRowHeight(row, max(table.rowHeight(row), row_height))

    def remove_product_row(self, index):
        if not self.can_edit or not index.isValid():
            return
        row = index.row()
        items, line = self.product_rows.pop(row)
        if items:
            self.removed_rows.append((items, replace(line, quantity=0)))
        self.model.removeRow(row)
        self.ui.statusLabel.hide()

    def choose_product(self):
        if not self.can_edit:
            return
        try:
            selection = self.product_picker(self)
        except SQLAlchemyError:
            self.show_error('Не удалось загрузить список товаров.')
            return
        if selection is None:
            return

        product, price = selection
        sizes = {}
        available = Counter()
        for stock in product.stock:
            sizes[stock.size_id] = stock.size
            available[stock.size_id] += max(stock.amount, 0)
        for items, line in self.product_rows + self.removed_rows:
            if line.product_id == product.id:
                for item in items:
                    sizes[item.size_id] = item.size
                    available[item.size_id] += 1
                available[line.size_id] -= line.quantity

        size = min((size for size in sizes.values() if available[size.id] > 0),
                   key=lambda size: (size_order(size.title), size.id), default=None)
        if size is None:
            self.show_error(f'«{product.name}»: нет доступных пар для добавления.')
            return
        self.add_product(product, size, 1, price)

    def add_product(self, product, size, quantity, price):
        self.ui.statusLabel.hide()
        for row, (items, line) in enumerate(self.product_rows):
            if not items and (line.product_id, line.size_id) == (product.id, size.id):
                line.unit_price = price
                self.model.item(row, 4).setText(format_price(price))
                quantity_box = self.ui.tblTovars.indexWidget(self.model.index(row, 3))
                new_quantity = line.quantity + quantity
                quantity_box.setMaximum(max(quantity_box.maximum(), new_quantity))
                quantity_box.setValue(new_quantity)
                return
        line = CartItem(product.id, size.id, product.name, size.title, price, quantity)
        self.append_product_row((), product, line)

    def save(self):
        if not self.can_edit:
            return
        if self.removed_rows and not self.product_rows:
            self.show_error('Добавьте хотя бы одну пару в заказ.')
            return

        order_date = self.ui.dateEdit.date().toPython()
        user_id = self.ui.cmbxUsers.currentData()
        if user_id is None:
            self.show_error('Выберите пользователя.')
            self.ui.cmbxUsers.setFocus()
            return

        additions = {row: line for row, (items, line) in enumerate(self.product_rows) if not items}
        try:
            with Session(self.database) as db, db.begin():
                if user_id != self.original_user_id and not is_customer(db.get(User, user_id)):
                    self.show_error('Клиент больше недоступен. Откройте карточку заново.')
                    return

                check_cart_prices(db, additions, date.today())
                result = db.execute(update(Order).where(
                    Order.id == self.order_id,
                    Order.order_date == self.original_date,
                    Order.user_id == self.original_user_id,
                ).values(order_date=order_date, user_id=user_id))
                if result.rowcount != 1:
                    self.show_error('Заказ изменён или удалён. Откройте карточку заново.')
                    return
                update_order_items(db, self.order_id, self.product_rows + self.removed_rows)
        except PricesChanged as error:
            for row, line in additions.items():
                line.unit_price = error.prices[line.product_id]
                self.model.item(row, 4).setText(format_price(line.unit_price))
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
