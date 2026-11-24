from pydantic import BaseModel
from datetime import date


class D1UnitModel(BaseModel):
    """Модель заказа с параметрами суммы."""
    d8_id: int
    d4_name: str
    d5_type: str
    order_amount: float
    commissioning_date: date

    class Config:
        orm_mode = True


class PersonnelModel(BaseModel):
    """Модель персонала магазина: ФИО, должность, подразделение."""
    personnel_id: int
    full_name: str
    position: str
    department: str
    hire_date: date

    class Config:
        orm_mode = True


class BonusRecordModel(BaseModel):
    """Запись о бонусе персонала (руб.) в точке учёта."""
    bonus_id: int
    personnel_id: int
    bonus_rub: float
    measurement_date: date
    control_point: str

    class Config:
        orm_mode = True
