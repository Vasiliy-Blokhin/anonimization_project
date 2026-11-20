import {
  fetchD37UnitList,
  getD39Telemetry,
  fetchPersonnel,
  fetchPersonnelDosimetry,
} from "./api.js";

// Карточки реакторных блоков с телеметрией мощности
export async function renderD40Units(container) {
  const d41Units = await fetchD37UnitList();
  container.innerHTML = "";
  for (const unit of d41Units) {
    const telemetry = await getD39Telemetry(unit.d8_id);
    const card = document.createElement("div");
    card.className = "d2-unit-card";
    card.innerHTML = `
      <h3>${unit.d4_name}</h3>
      <p>Тип: ${unit.d5_type}</p>
      <p>Тепловая мощность: ${telemetry.thermal_power_mwt} МВт</p>
      <p>Давление в контуре: ${telemetry.coolant_pressure_mpa} МПа</p>
    `;
    container.appendChild(card);
  }
}

// Таблица персонала с суммарной дозой за период
export async function renderPersonnelTable(container) {
  const personnel = await fetchPersonnel();
  container.innerHTML = "";
  const table = document.createElement("table");
  table.innerHTML = "<tr><th>ФИО</th><th>Должность</th><th>Подразделение</th><th>Доза, мЗв</th></tr>";
  for (const person of personnel) {
    const dosimetry = await fetchPersonnelDosimetry(person.personnel_id);
    const totalDose = dosimetry.reduce((sum, rec) => sum + rec.dose_msv, 0);
    const row = document.createElement("tr");
    row.innerHTML = `
      <td>${person.full_name}</td>
      <td>${person.position}</td>
      <td>${person.department}</td>
      <td>${totalDose.toFixed(2)}</td>
    `;
    table.appendChild(row);
  }
  container.appendChild(table);
}
