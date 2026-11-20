from pydantic import BaseModel
from datetime import date


class D1UnitModel(BaseModel):
    """Модель реакторного блока с параметрами мощности."""
    d8_id: int
    d4_name: str
    d5_type: str
    thermal_power_mwt: float
    commissioning_date: date

    class Config:
        orm_mode = True


class PersonnelModel(BaseModel):
    """Модель персонала АЭС: ФИО, должность, подразделение."""
    personnel_id: int
    full_name: str
    position: str
    department: str
    hire_date: date

    class Config:
        orm_mode = True


class DosimetryRecordModel(BaseModel):
    """Дозиметрическая запись персонала (мЗв) в точке контроля."""
    dosimetry_id: int
    personnel_id: int
    dose_msv: float
    measurement_date: date
    control_point: str

    class Config:
        orm_mode = True
