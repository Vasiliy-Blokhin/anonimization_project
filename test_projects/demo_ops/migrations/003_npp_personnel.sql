-- Миграция 003: персонал АЭС — допуски и кадровые данные.
CREATE TABLE IF NOT EXISTS npp_personnel.personnel (
    personnel_id serial PRIMARY KEY,
    full_name varchar(150) NOT NULL,
    position varchar(100),
    department varchar(100),
    hire_date date
);

CREATE TABLE IF NOT EXISTS npp_personnel.access_permits (
    permit_id serial PRIMARY KEY,
    personnel_id integer REFERENCES npp_personnel.personnel(personnel_id),
    zone varchar(50),
    valid_until date
);
