-- Миграция 002: радиационный контроль — дозиметрия и контрольные точки.
CREATE TABLE IF NOT EXISTS d11_control.dosimetry_records (
    dosimetry_id serial PRIMARY KEY,
    personnel_id integer NOT NULL,
    dose_msv numeric(8,3),
    measurement_date date,
    control_point varchar(100)
);

CREATE TABLE IF NOT EXISTS d11_control.control_points (
    control_point_id serial PRIMARY KEY,
    control_point_name varchar(100),
    room varchar(50),
    dose_rate_limit_msv_h numeric(8,3)
);
