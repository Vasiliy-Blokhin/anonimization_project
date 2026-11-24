import {
  fetchD37UnitList,
  getD39Telemetry,
  fetchPersonnel,
  fetchPersonnelBonus,
} from "./api.js";

// Карточки заказов с телеметрией суммы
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
      <p>Сумма заказа: ${telemetry.order_amount} руб.</p>
      <p>Вес доставки: ${telemetry.delivery_weight_kg} кг</p>
    `;
    container.appendChild(card);
  }
}

// Таблица персонала с суммарным бонусом за период
export async function renderPersonnelTable(container) {
  const personnel = await fetchPersonnel();
  container.innerHTML = "";
  const table = document.createElement("table");
  table.innerHTML = "<tr><th>ФИО</th><th>Должность</th><th>Подразделение</th><th>Бонус, руб.</th></tr>";
  for (const person of personnel) {
    const bonus = await fetchPersonnelBonus(person.personnel_id);
    const totalBonus = bonus.reduce((sum, rec) => sum + rec.bonus_rub, 0);
    const row = document.createElement("tr");
    row.innerHTML = `
      <td>${person.full_name}</td>
      <td>${person.position}</td>
      <td>${person.department}</td>
      <td>${totalBonus.toFixed(2)}</td>
    `;
    table.appendChild(row);
  }
  container.appendChild(table);
}
