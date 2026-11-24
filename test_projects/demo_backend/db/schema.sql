-- Демо-схема «учёт заказов» (демо-данные интернет-магазина).
-- Несколько схем в одной БД: order_core, delivery_control, shop_personnel.

CREATE SCHEMA order_core;
CREATE SCHEMA delivery_control;
CREATE SCHEMA shop_personnel;

-- ---------- order_core ----------

CREATE TABLE order_core.order_units (
    unit_id serial PRIMARY KEY,
    order_name varchar(100) NOT NULL,
    order_channel varchar(50),
    order_amount numeric(8,1),
    commissioning_date date
);

CREATE TABLE order_core.order_items (
    item_id serial PRIMARY KEY,
    unit_id int REFERENCES order_core.order_units(unit_id),
    item_number varchar(50) NOT NULL,
    discount_percent numeric(4,2),
    bonus_points numeric(10,2)
);

CREATE TABLE order_core.discount_campaigns (
    campaign_id serial PRIMARY KEY,
    unit_id int REFERENCES order_core.order_units(unit_id),
    campaign_start date,
    campaign_end date,
    campaign_days int
);

CREATE INDEX idx_order_items_unit ON order_core.order_items(unit_id);
CREATE INDEX idx_campaigns_unit ON order_core.discount_campaigns(unit_id);

CREATE VIEW order_core.v_order_load AS
SELECT
    u.order_name,
    u.order_channel,
    COUNT(a.item_id) AS item_count,
    SUM(a.bonus_points) AS total_bonus
FROM
    order_core.order_units u
LEFT JOIN
    order_core.order_items a
ON
    a.unit_id = u.unit_id
GROUP BY
    u.unit_id, u.order_name, u.order_channel;

CREATE FUNCTION order_core.get_order_amount(p_unit_id int)
RETURNS numeric
LANGUAGE sql
AS $$
    SELECT order_amount
    FROM order_core.order_units
    WHERE unit_id = p_unit_id;
$$;

ALTER TABLE order_core.order_items
ADD CONSTRAINT chk_discount CHECK (discount_percent > 0 AND discount_percent <= 20);

-- ---------- delivery_control ----------

CREATE TABLE delivery_control.shipment_readings (
    reading_id serial PRIMARY KEY,
    unit_id int,
    shipment_location varchar(150),
    shipment_cost_rub numeric(10,4),
    measured_at timestamp
);

CREATE TABLE delivery_control.delivery_zones (
    zone_id serial PRIMARY KEY,
    zone_name varchar(100) NOT NULL,
    zone_cost_limit numeric(10,4),
    zone_supervisor varchar(120)
);

CREATE INDEX idx_shipment_readings_unit ON delivery_control.shipment_readings(unit_id);
CREATE INDEX idx_shipment_readings_time ON delivery_control.shipment_readings(measured_at);

CREATE FUNCTION delivery_control.zone_excess(p_zone_id int)
RETURNS int
LANGUAGE sql
AS $$
    SELECT COUNT(*)::int
    FROM delivery_control.shipment_readings r
    JOIN delivery_control.delivery_zones z ON z.zone_id = p_zone_id
    WHERE r.shipment_cost_rub > z.zone_cost_limit;
$$;

ALTER TABLE delivery_control.shipment_readings
ADD CONSTRAINT chk_level_nonneg CHECK (shipment_cost_rub >= 0);

-- ---------- shop_personnel ----------

CREATE TABLE shop_personnel.shop_employees (
    employee_id serial PRIMARY KEY,
    full_name varchar(150) NOT NULL,
    personnel_number varchar(30) UNIQUE,
    access_group varchar(30),
    bonus_accum numeric(10,4) DEFAULT 0
);

CREATE TABLE shop_personnel.bonus_logs (
    bonus_id serial PRIMARY KEY,
    employee_id int REFERENCES shop_personnel.shop_employees(employee_id),
    bonus_date date,
    bonus_rub numeric(10,4),
    work_zone varchar(100)
);

CREATE INDEX idx_bonus_logs_employee ON shop_personnel.bonus_logs(employee_id);

CREATE FUNCTION shop_personnel.get_employee_bonus(p_employee_id int)
RETURNS numeric
LANGUAGE sql
AS $$
    SELECT COALESCE(SUM(bonus_rub), 0)
    FROM shop_personnel.bonus_logs
    WHERE employee_id = p_employee_id;
$$;

ALTER TABLE shop_personnel.shop_employees
ADD CONSTRAINT chk_bonus_accum CHECK (bonus_accum >= 0);

-- ---------- тестовые данные ----------

INSERT INTO order_core.order_units (order_name, order_channel, order_amount, commissioning_date) VALUES
    ('Заказ №1001', 'Онлайн', 3200.0, '2024-06-10'),
    ('Заказ №1002', 'Розница', 3200.0, '2025-10-23'),
    ('Заказ №1003', 'Партнёрский', 3200.0, '2023-12-05');

INSERT INTO order_core.order_items (unit_id, item_number, discount_percent, bonus_points) VALUES
    (1, 'SKU-A101', 4.40, 42000.00),
    (1, 'SKU-A102', 4.40, 41500.50),
    (2, 'SKU-B205', 4.95, 38000.00),
    (3, 'SKU-C311', 2.00, 55000.75),
    (3, 'SKU-C312', 2.00, 54800.25);

INSERT INTO order_core.discount_campaigns (unit_id, campaign_start, campaign_end, campaign_days) VALUES
    (1, '2024-01-01', '2024-12-31', 7200),
    (2, '2024-01-01', '2024-12-31', 7800),
    (3, '2024-01-01', '2024-12-31', 6500);

INSERT INTO delivery_control.delivery_zones (zone_name, zone_cost_limit, zone_supervisor) VALUES
    ('Склад, ряд 12', 0.0500, 'Петров И.С.'),
    ('Склад №2', 0.0200, 'Сидорова А.В.'),
    ('Пункт выдачи', 0.0100, 'Козлов Д.Н.');

INSERT INTO delivery_control.shipment_readings (unit_id, shipment_location, shipment_cost_rub, measured_at) VALUES
    (1, 'Склад, ряд 12', 0.0412, '2026-11-01 08:30:00'),
    (1, 'Склад, ряд 8', 0.0120, '2026-11-01 08:35:00'),
    (2, 'Склад, ряд 12', 0.0377, '2026-11-01 09:00:00'),
    (3, 'Пункт выдачи', 0.0043, '2026-11-01 09:15:00'),
    (3, 'Склад, ряд 12', 0.0521, '2026-11-01 09:20:00');

INSERT INTO shop_personnel.shop_employees (full_name, personnel_number, access_group, bonus_accum) VALUES
    ('Иванов Сергей Петрович', 'П-1001', 'A', 3.2500),
    ('Смирнова Ольга Викторовна', 'П-1002', 'B', 1.7800),
    ('Кузнецов Андрей Дмитриевич', 'П-1003', 'A', 4.1100);

INSERT INTO shop_personnel.bonus_logs (employee_id, bonus_date, bonus_rub, work_zone) VALUES
    (1, '2026-10-28', 0.1200, 'Склад, ряд 12'),
    (1, '2026-10-29', 0.0800, 'Склад №2'),
    (2, '2026-10-28', 0.0500, 'Пункт выдачи'),
    (3, '2026-10-30', 0.1500, 'Склад, ряд 12'),
    (3, '2026-10-31', 0.0600, 'Склад №2');
