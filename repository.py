from typing import Optional

from sqlalchemy.orm import Session

from app.plugins.sendcloud.models import SendcloudParcelORM, SendcloudReturnLabelORM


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


class SendcloudReturnLabelRepository:
    def __init__(self, db: Session):
        self.db = db

    def for_return(self, return_id: int) -> Optional[SendcloudReturnLabelORM]:
        return self.db.query(SendcloudReturnLabelORM).filter(SendcloudReturnLabelORM.return_id == return_id).first()

    def for_returns(self, return_ids: list) -> dict:
        if not return_ids:
            return {}
        rows = self.db.query(SendcloudReturnLabelORM).filter(SendcloudReturnLabelORM.return_id.in_(return_ids)).all()
        return {row.return_id: row for row in rows}

    def add(self, label: SendcloudReturnLabelORM) -> SendcloudReturnLabelORM:
        self.db.add(label)
        return label

    def commit(self) -> None:
        self.db.commit()
