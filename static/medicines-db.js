// Medicines list stored on the Pi in static/medicines.json (fast, works with no internet).
// To add or change a medicine, edit that file: {"category": ..., "name": ..., "used_for": ...}.
let _medicines;
window.loadMedicines = async function () {
  if (!_medicines) {
    const r = await fetch('/static/medicines.json');
    if (!r.ok) throw new Error('Could not load medicines.json');
    _medicines = await r.json();
  }
  return _medicines;
};

// Search by name, category or what it is used for. Names that start with the text come first.
window.searchMedicines = async function (q, limit = Infinity) {
  const all = await loadMedicines();
  const s = String(q || '').trim().toLowerCase();
  if (!s) return all.slice(0, limit);
  const hits = all.filter(m => (m.name + ' ' + m.category + ' ' + m.used_for).toLowerCase().includes(s));
  const rank = m => m.name.toLowerCase().startsWith(s) ? 0 : m.name.toLowerCase().includes(s) ? 1 : 2;
  return hits.sort((a, b) => rank(a) - rank(b)).slice(0, limit);
};
