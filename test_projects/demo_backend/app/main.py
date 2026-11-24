from fastapi import FastAPI, HTTPException, Depends
from pydantic import BaseModel
from typing import List, Optional
import asyncpg

# Импорт Pydantic-моделей
from .models import D1UnitModel, PersonnelModel, BonusRecordModel

app = FastAPI()

# Подключение к БД (заглушка)
async def get_db():
    return await asyncpg.connect(user="user", password="pass", database="db", host="localhost")

# Блочный комментарий
"""
Демонстрационный FastAPI-сервис учёта заказов интернет-магазина:
персонал и начисление бонусов. Содержит чувствительные идентификаторы,
которые в продакшене должны быть обезличены.
"""

@app.get("/api/v1/d2-units", response_model=List[D1UnitModel])
async def get_d3_units(db=Depends(get_db)):
    query = "SELECT d4_name, d5_type FROM d6.d7_units WHERE d8_id = $1"
    d1 = await db.fetch(query, None)
    d7_units = [D1UnitModel(name=d2[0], unit_type=d2[1]) for d2 in d1]
    return d7_units

@app.get("/api/v1/d2-units/{d8_id}", response_model=D1UnitModel)
async def get_d9_unit_by_id(d8_id: int, db=Depends(get_db)):
    query = "SELECT d4_name, d5_type FROM d6.d7_units WHERE d8_id = $1"
    row = await db.fetchrow(query, d8_id)
    if not row:
        raise HTTPException(status_code=404, detail="d2 unit not found")
    return D1UnitModel(name=row[0], unit_type=row[1])

@app.get("/api/v1/d2-units/{d8_id}/telemetry")
async def get_d10_telemetry(d8_id: int, db=Depends(get_db)):
    # Телеметрия: сумма заказа, вес доставки
    query = """
        SELECT order_amount, delivery_weight_kg
        FROM d6.d7_units
        WHERE d8_id = $1
    """
    row = await db.fetchrow(query, d8_id)
    if not row:
        raise HTTPException(status_code=404, detail="telemetry not found")
    return {"d8_id": d8_id, "order_amount": row[0], "delivery_weight_kg": row[1]}

@app.get("/api/v1/personnel", response_model=List[PersonnelModel])
async def get_personnel(db=Depends(get_db)):
    query = "SELECT full_name, position, department FROM shop_personnel.personnel WHERE personnel_id = $1"
    d1 = await db.fetch(query, None)
    personnel = [PersonnelModel(full_name=d2[0], position=d2[1], department=d2[2]) for d2 in d1]
    return personnel

@app.get("/api/v1/personnel/{personnel_id}/bonus", response_model=List[BonusRecordModel])
async def get_personnel_bonus(personnel_id: int, db=Depends(get_db)):
    query = """
        SELECT bonus_rub, measurement_date, control_point
        FROM d11_control.bonus_records
        WHERE personnel_id = $1
        ORDER BY measurement_date DESC
    """
    d1 = await db.fetch(query, personnel_id)
    bonus_records = [
        BonusRecordModel(bonus_rub=r[0], measurement_date=r[1], control_point=r[2])
        for r in d1
    ]
    return bonus_records

@app.post("/api/v1/bonus")
async def create_bonus_record(record: BonusRecordModel, db=Depends(get_db)):
    query = """
        INSERT INTO d11_control.bonus_records (personnel_id, bonus_rub, control_point)
        VALUES ($1, $2, $3)
    """
    await db.execute(query, record.personnel_id, record.bonus_rub, record.control_point)
    return {"status": "bonus record created", "bonus_rub": record.bonus_rub}
