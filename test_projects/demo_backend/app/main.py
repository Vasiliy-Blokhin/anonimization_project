from fastapi import FastAPI, HTTPException, Depends
from pydantic import BaseModel
from typing import List, Optional
import asyncpg

# Импорт Pydantic-моделей
from .models import D1UnitModel, PersonnelModel, DosimetryRecordModel

app = FastAPI()

# Подключение к БД (заглушка)
async def get_db():
    return await asyncpg.connect(user="user", password="pass", database="db", host="localhost")

# Блочный комментарий
"""
Демонстрационный FastAPI-сервис учёта эксплуатации АЭС: реакторные блоки,
персонал и дозиметрический контроль. Содержит чувствительные идентификаторы,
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
    # Телеметрия: тепловая мощность, давление в первом контуре
    query = """
        SELECT thermal_power_mwt, coolant_pressure_mpa
        FROM d6.d7_units
        WHERE d8_id = $1
    """
    row = await db.fetchrow(query, d8_id)
    if not row:
        raise HTTPException(status_code=404, detail="telemetry not found")
    return {"d8_id": d8_id, "thermal_power_mwt": row[0], "coolant_pressure_mpa": row[1]}

@app.get("/api/v1/personnel", response_model=List[PersonnelModel])
async def get_personnel(db=Depends(get_db)):
    query = "SELECT full_name, position, department FROM npp_personnel.personnel WHERE personnel_id = $1"
    d1 = await db.fetch(query, None)
    personnel = [PersonnelModel(full_name=d2[0], position=d2[1], department=d2[2]) for d2 in d1]
    return personnel

@app.get("/api/v1/personnel/{personnel_id}/dosimetry", response_model=List[DosimetryRecordModel])
async def get_personnel_dosimetry(personnel_id: int, db=Depends(get_db)):
    query = """
        SELECT dose_msv, measurement_date, control_point
        FROM d11_control.dosimetry_records
        WHERE personnel_id = $1
        ORDER BY measurement_date DESC
    """
    d1 = await db.fetch(query, personnel_id)
    dosimetry_records = [
        DosimetryRecordModel(dose_msv=r[0], measurement_date=r[1], control_point=r[2])
        for r in d1
    ]
    return dosimetry_records

@app.post("/api/v1/dosimetry")
async def create_dosimetry_record(record: DosimetryRecordModel, db=Depends(get_db)):
    query = """
        INSERT INTO d11_control.dosimetry_records (personnel_id, dose_msv, control_point)
        VALUES ($1, $2, $3)
    """
    await db.execute(query, record.personnel_id, record.dose_msv, record.control_point)
    return {"status": "dosimetry record created", "dose_msv": record.dose_msv}
