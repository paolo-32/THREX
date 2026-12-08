"""Base class for the SQLAlchemy models.

The models only map existing tables. The schema comes from the migrations
(there is no autogenerate), and the database enforces the integrity rules.
"""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass
