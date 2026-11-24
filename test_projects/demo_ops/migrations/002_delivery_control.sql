-- Миграция 002: контроль доставки — отгрузки и контрольные точки.
CREATE TABLE IF NOT EXISTS d11_control.bonus_records (
    bonus_id serial PRIMARY KEY,
    personnel_id integer NOT NULL,
    bonus_rub numeric(8,3),
    measurement_date date,
    control_point varchar(100)
);

CREATE TABLE IF NOT EXISTS d11_control.control_points (
    control_point_id serial PRIMARY KEY,
    control_point_name varchar(100),
    room varchar(50),
    bonus_rate_limit_rub_h numeric(8,3)
);
