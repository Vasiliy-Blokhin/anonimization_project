const API_BASE = "/api/v1";

async function fetchD37UnitList() {
  const res = await fetch(`${API_BASE}/d2-units`);
  if (!res.ok) throw new Error("Failed to fetch d2 unit list");
  return res.json();
}

async function fetchD38UnitById(d31Id) {
  const res = await fetch(`${API_BASE}/d2-units/${d31Id}`);
  if (!res.ok) throw new Error("Failed to fetch d2 unit");
  return res.json();
}

async function getD39Telemetry(d31Id) {
  const res = await fetch(`${API_BASE}/d2-units/${d31Id}/telemetry`);
  if (!res.ok) throw new Error("Failed to fetch d2 telemetry");
  return res.json();
}

async function fetchPersonnel() {
  const res = await fetch(`${API_BASE}/personnel`);
  if (!res.ok) throw new Error("Failed to fetch personnel");
  return res.json();
}

async function fetchPersonnelDosimetry(personnelId) {
  const res = await fetch(`${API_BASE}/personnel/${personnelId}/dosimetry`);
  if (!res.ok) throw new Error("Failed to fetch personnel dosimetry");
  return res.json();
}

export {
  fetchD37UnitList,
  fetchD38UnitById,
  getD39Telemetry,
  fetchPersonnel,
  fetchPersonnelDosimetry,
};
