from typing import Optional

from sqlalchemy.orm import Session

from app.plugins.sendcloud.models import SendcloudParcelORM


class SendcloudParcelRepository:
    def __init__(self, db: Session):
        self.db = db

    def for_order(self, order_id: int) -> Optional[SendcloudParcelORM]:
        return self.db.query(SendcloudParcelORM).filter(SendcloudParcelORM.order_id == order_id).first()

    def by_parcel_id(self, parcel_id: int) -> Optional[SendcloudParcelORM]:
        return self.db.query(SendcloudParcelORM).filter(SendcloudParcelORM.parcel_id == parcel_id).first()

    def add(self, parcel: SendcloudParcelORM) -> SendcloudParcelORM:
        self.db.add(parcel)
        return parcel

    def delete(self, parcel: SendcloudParcelORM) -> None:
        self.db.delete(parcel)

    def commit(self) -> None:
        self.db.commit()
