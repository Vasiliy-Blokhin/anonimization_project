-- Тестовая схема «эксплуатация реакторов» (тематика: атомная энергетика).
-- Несколько схем в одной БД: reactor_core, radiation_control, npp_personnel.

CREATE SCHEMA reactor_core;
CREATE SCHEMA radiation_control;
CREATE SCHEMA npp_personnel;

-- ---------- reactor_core ----------

CREATE TABLE reactor_core.reactor_units (
    unit_id serial PRIMARY KEY,
    reactor_name varchar(100) NOT NULL,
    reactor_type varchar(50),
    thermal_power_mwt numeric(8,1),
    commissioning_date date
);

CREATE TABLE reactor_core.fuel_assemblies (
    assembly_id serial PRIMARY KEY,
    unit_id int REFERENCES reactor_core.reactor_units(unit_id),
    assembly_number varchar(50) NOT NULL,
    enrichment_percent numeric(4,2),
    burnup_mwdkg numeric(10,2)
);

CREATE TABLE reactor_core.burnup_campaigns (
    campaign_id serial PRIMARY KEY,
    unit_id int REFERENCES reactor_core.reactor_units(unit_id),
    campaign_start date,
    campaign_end date,
    campaign_operating_hours int
);

CREATE INDEX idx_fuel_assemblies_unit ON reactor_core.fuel_assemblies(unit_id);
CREATE INDEX idx_campaigns_unit ON reactor_core.burnup_campaigns(unit_id);

CREATE VIEW reactor_core.v_reactor_load AS
SELECT
    u.reactor_name,
    u.reactor_type,
    COUNT(a.assembly_id) AS assembly_count,
    SUM(a.burnup_mwdkg) AS total_burnup
FROM
    reactor_core.reactor_units u
LEFT JOIN
    reactor_core.fuel_assemblies a
ON
    a.unit_id = u.unit_id
GROUP BY
    u.unit_id, u.reactor_name, u.reactor_type;

CREATE FUNCTION reactor_core.get_reactor_power(p_unit_id int)
RETURNS numeric
LANGUAGE sql
AS $$
    SELECT thermal_power_mwt
    FROM reactor_core.reactor_units
    WHERE unit_id = p_unit_id;
$$;

ALTER TABLE reactor_core.fuel_assemblies
ADD CONSTRAINT chk_enrichment CHECK (enrichment_percent > 0 AND enrichment_percent <= 20);

-- ---------- radiation_control ----------

CREATE TABLE radiation_control.dosimeter_readings (
    reading_id serial PRIMARY KEY,
    unit_id int,
    dosimeter_location varchar(150),
    radiation_level_msv numeric(10,4),
    measured_at timestamp
);

CREATE TABLE radiation_control.radiation_zones (
    zone_id serial PRIMARY KEY,
    zone_name varchar(100) NOT NULL,
    radiation_limit_msv numeric(10,4),
    zone_supervisor varchar(120)
);

CREATE INDEX idx_dosimeter_readings_unit ON radiation_control.dosimeter_readings(unit_id);
CREATE INDEX idx_dosimeter_readings_time ON radiation_control.dosimeter_readings(measured_at);

CREATE FUNCTION radiation_control.zone_excess(p_zone_id int)
RETURNS int
LANGUAGE sql
AS $$
    SELECT COUNT(*)::int
    FROM radiation_control.dosimeter_readings r
    JOIN radiation_control.radiation_zones z ON z.zone_id = p_zone_id
    WHERE r.radiation_level_msv > z.radiation_limit_msv;
$$;

ALTER TABLE radiation_control.dosimeter_readings
ADD CONSTRAINT chk_level_nonneg CHECK (radiation_level_msv >= 0);

-- ---------- npp_personnel ----------

CREATE TABLE npp_personnel.plant_employees (
    employee_id serial PRIMARY KEY,
    full_name varchar(150) NOT NULL,
    personnel_number varchar(30) UNIQUE,
    access_group varchar(30),
    dose_accum numeric(10,4) DEFAULT 0
);

CREATE TABLE npp_personnel.dose_logs (
    dose_id serial PRIMARY KEY,
    employee_id int REFERENCES npp_personnel.plant_employees(employee_id),
    dose_date date,
    dose_ms numeric(10,4),
    work_zone varchar(100)
);

CREATE INDEX idx_dose_logs_employee ON npp_personnel.dose_logs(employee_id);

CREATE FUNCTION npp_personnel.get_employee_dose(p_employee_id int)
RETURNS numeric
LANGUAGE sql
AS $$
    SELECT COALESCE(SUM(dose_ms), 0)
    FROM npp_personnel.dose_logs
    WHERE employee_id = p_employee_id;
$$;

ALTER TABLE npp_personnel.plant_employees
ADD CONSTRAINT chk_dose_accum CHECK (dose_accum >= 0);

-- ---------- тестовые данные ----------

INSERT INTO reactor_core.reactor_units (reactor_name, reactor_type, thermal_power_mwt, commissioning_date) VALUES
    ('Энергоблок №1', 'ВВЭР-1000', 3200.0, '1984-06-10'),
    ('Энергоблок №2', 'ВВЭР-1200', 3200.0, '2020-10-23'),
    ('Энергоблок №3', 'РБМК-1000', 3200.0, '1979-12-05');

INSERT INTO reactor_core.fuel_assemblies (unit_id, assembly_number, enrichment_percent, burnup_mwdkg) VALUES
    (1, 'ТВС-2М-А101', 4.40, 42000.00),
    (1, 'ТВС-2М-А102', 4.40, 41500.50),
    (2, 'ТВСА-Б205', 4.95, 38000.00),
    (3, 'КЭ-311', 2.00, 55000.75),
    (3, 'КЭ-312', 2.00, 54800.25);

INSERT INTO reactor_core.burnup_campaigns (unit_id, campaign_start, campaign_end, campaign_operating_hours) VALUES
    (1, '2024-01-01', '2024-12-31', 7200),
    (2, '2024-01-01', '2024-12-31', 7800),
    (3, '2024-01-01', '2024-12-31', 6500);

INSERT INTO radiation_control.radiation_zones (zone_name, radiation_limit_msv, zone_supervisor) VALUES
    ('Реакторный зал', 0.0500, 'Петров И.С.'),
    ('Турбинный отдел', 0.0200, 'Сидорова А.В.'),
    ('Резервуарный парк', 0.0100, 'Козлов Д.Н.');

INSERT INTO radiation_control.dosimeter_readings (unit_id, dosimeter_location, radiation_level_msv, measured_at) VALUES
    (1, 'Реакторный зал, отм. +12.000', 0.0412, '2026-11-01 08:30:00'),
    (1, 'Турбинный отдел, отм. +8.000', 0.0120, '2026-11-01 08:35:00'),
    (2, 'Реакторный зал, отм. +12.000', 0.0377, '2026-11-01 09:00:00'),
    (3, 'Резервуарный парк', 0.0043, '2026-11-01 09:15:00'),
    (3, 'Реакторный зал, отм. +12.000', 0.0521, '2026-11-01 09:20:00');

INSERT INTO npp_personnel.plant_employees (full_name, personnel_number, access_group, dose_accum) VALUES
    ('Иванов Сергей Петрович', 'П-1001', 'A', 3.2500),
    ('Смирнова Ольга Викторовна', 'П-1002', 'B', 1.7800),
    ('Кузнецов Андрей Дмитриевич', 'П-1003', 'A', 4.1100);

INSERT INTO npp_personnel.dose_logs (employee_id, dose_date, dose_ms, work_zone) VALUES
    (1, '2026-10-28', 0.1200, 'Реакторный зал'),
    (1, '2026-10-29', 0.0800, 'Турбинный отдел'),
    (2, '2026-10-28', 0.0500, 'Резервуарный парк'),
    (3, '2026-10-30', 0.1500, 'Реакторный зал'),
    (3, '2026-10-31', 0.0600, 'Турбинный отдел');
