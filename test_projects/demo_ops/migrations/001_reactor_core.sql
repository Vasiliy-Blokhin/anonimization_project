-- Миграция 001: реакторное отделение — учёт блоков и телеметрии.
CREATE TABLE IF NOT EXISTS d6.d7_units (
    d8_id serial PRIMARY KEY,
    d4_name varchar(100) NOT NULL,
    d5_type varchar(50),
    thermal_power_mwt numeric(8,1),
    commissioning_date date
);

CREATE TABLE IF NOT EXISTS d6.d42_telemetry (
    telemetry_id serial PRIMARY KEY,
    d8_id integer REFERENCES d6.d7_units(d8_id),
    thermal_power_mwt numeric(8,1),
    coolant_pressure_mpa numeric(6,2),
    measured_at timestamp DEFAULT now()
);
