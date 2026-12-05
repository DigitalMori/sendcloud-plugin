"""One Sendcloud parcel per order (the plugin owns its table)."""

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text

from app.core.utils import utc_now
from app.db.base import Base


class SendcloudParcelORM(Base):
    __tablename__ = "sendcloud_parcels"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    order_id = Column(Integer, ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    parcel_id = Column(Integer, nullable=False, unique=True, index=True)  # Sendcloud's id
    carrier = Column(String(80), nullable=True)
    tracking_number = Column(String(120), nullable=True, index=True)
    tracking_url = Column(Text, nullable=True)
    label_url = Column(Text, nullable=True)
    status_id = Column(Integer, nullable=True)
    status_message = Column(String(200), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class SendcloudReturnLabelORM(Base):
    """The return label of one return (the plugin owns its table)."""

    __tablename__ = "sendcloud_return_labels"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    return_id = Column(Integer, ForeignKey("order_returns.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    sendcloud_return_id = Column(Integer, nullable=False, unique=True, index=True)  # Sendcloud's id
    parcel_id = Column(Integer, nullable=True)
    carrier = Column(String(80), nullable=True)
    tracking_number = Column(String(120), nullable=True)
    tracking_url = Column(Text, nullable=True)
    label_url = Column(Text, nullable=True)
    emailed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)
