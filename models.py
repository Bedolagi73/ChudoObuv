# This Python file uses the following encoding: utf-8
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import create_engine, event, Column, Integer, String, ForeignKey, Date, Float, Text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session, declarative_base, relationship

DATABASE_FILE = Path(__file__).resolve().with_name('chudo_obuv.sqlite3')
engine = create_engine(URL.create('sqlite', database=str(DATABASE_FILE)))


@event.listens_for(engine, 'connect')
def configure_sqlite(connection, _record):
    # SQLAlchemy управляет BEGIN для чтения, записи и создания таблиц.
    connection.isolation_level = None
    connection.execute('PRAGMA foreign_keys = ON')
    connection.create_function('casefold', 1, str.casefold, deterministic=True)


@event.listens_for(engine, 'begin')
def begin_sqlite(connection):
    statement = 'BEGIN IMMEDIATE' if connection.get_execution_options().get('write') else 'BEGIN'
    connection.exec_driver_sql(statement)


@contextmanager
def write_session(database):
    # Резервируем запись до чтения текущих остатков или состава заказа.
    with Session(database.execution_options(write=True)) as db, db.begin():
        yield db

Base = declarative_base()

class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    surname = Column(String, nullable=False)
    patronymic = Column(String)
    user_login = Column('login', String, nullable=False)
    role_id = Column(Integer, ForeignKey("roles.id"), nullable=False)
    role = relationship("Role", back_populates="users", lazy="joined")
    orders = relationship("Order", back_populates="user", passive_deletes="all")

    def __str__(self):
        return ' '.join(part for part in (self.surname, self.name, self.patronymic) if part)


class Role(Base):
    __tablename__ = "roles"
    id = Column(Integer, primary_key=True, index=True)
    title = Column('name', String, nullable=False)
    users = relationship("User", back_populates="role", lazy="joined")

class Product(Base):
    __tablename__ = "products"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    subcathegory_id = Column('sub_cat_id', Integer, ForeignKey("sub_categories.id"), nullable=False)
    manufacturer_id = Column(Integer, ForeignKey("manufacturers.id"), nullable=False)
    description = Column(Text, nullable=False)
    composition = Column('content', Text, nullable=False)
    price = Column(Float, nullable=False)
    image = Column('image_path', String, nullable=False)
    subcathegory = relationship("Subcathegory", lazy="joined")
    manufacturer = relationship("Manufacturer", lazy="joined")
    # остатки по размерам: строки product_items (размер + количество)
    stock = relationship("Stock", lazy="selectin")
    order_items = relationship("OrderItem", back_populates="product", passive_deletes="all")

class Cathegory(Base):
    __tablename__ = "categories"
    id = Column(Integer, primary_key=True, index=True)
    title = Column('name', String, nullable=False)
    subcathegories = relationship("Subcathegory", back_populates="cathegory")

class Subcathegory(Base):
    __tablename__ = "sub_categories"
    id = Column(Integer, primary_key=True, index=True)
    title = Column('name', String, nullable=False)
    # подкатегория принадлежит категории: «Кроссовки» детские и женские — разные строки
    cathegory_id = Column('category_id', Integer, ForeignKey("categories.id"), nullable=False)
    cathegory = relationship("Cathegory", back_populates="subcathegories", lazy="joined")

class Manufacturer(Base):
    __tablename__ = "manufacturers"
    id = Column(Integer, primary_key=True, index=True)
    title = Column('name', String, nullable=False)

class Size(Base):
    __tablename__ = "sizes"
    id = Column(Integer, primary_key=True, index=True)
    title = Column('name', String, nullable=False)

class Stock(Base):
    __tablename__ = "product_items"
    __table_args__ = {'sqlite_autoincrement': True}
    id = Column(Integer, primary_key=True, index=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False)
    size_id = Column(Integer, ForeignKey("sizes.id"), nullable=False)
    amount = Column(Integer, nullable=False)
    size = relationship("Size", lazy="joined")

class OrderItem(Base):
    __tablename__ = "order_items"
    __table_args__ = {'sqlite_autoincrement': True}
    id = Column(Integer, primary_key=True, index=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False)
    order_id = Column(Integer, ForeignKey("orders.id"), nullable=False)
    size_id = Column(Integer, ForeignKey("sizes.id"), nullable=False)
    price = Column(Float, nullable=False)
    order = relationship("Order", back_populates="items")
    product = relationship("Product", back_populates="order_items", lazy="joined")
    size = relationship("Size", lazy="joined")

class Order(Base):
    __tablename__ = "orders"
    __table_args__ = {'sqlite_autoincrement': True}
    id = Column(Integer, primary_key=True, index=True)
    order_date = Column('date', Date, nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    user = relationship("User", back_populates="orders", lazy="joined")
    # состав заказа: строки order_items; каждая строка соответствует одной паре
    items = relationship("OrderItem", back_populates="order", lazy="selectin")

def create(bind=engine):
    Base.metadata.create_all(bind=bind)
