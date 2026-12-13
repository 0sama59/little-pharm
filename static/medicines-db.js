// Reads the medicines database in Supabase (table "medicines", imported from openFDA drug labels).
// The key below is Supabase's publishable key: it is meant to be public and can only READ this table.
// Needs internet on the device that opens the page (not on the Pi).
const SUPABASE_URL = 'https://dclgeukzfvoiavnvpzsq.supabase.co';
const SUPABASE_KEY = 'sb_publishable_U3xQRHq5dgEayDjw2lilcA_VmNvGw1n';

async function medicinesQuery(params) {
  const r = await fetch(SUPABASE_URL + '/rest/v1/medicines?' + params, {
    headers: { apikey: SUPABASE_KEY, Prefer: 'count=exact' },
  });
  if (!r.ok) throw new Error('Medicines database error ' + r.status);
  const total = Number((r.headers.get('content-range') || '').split('/')[1]) || 0;
  return { rows: await r.json(), total };
}

// Search by generic or brand name. Returns up to `limit` rows starting at `offset`.
window.searchMedicines = async function (q, limit = 25, offset = 0, withTotal = false) {
  const safe = String(q || '').replace(/[^\p{L}\p{N} \-]/gu, ' ').trim();
  let p = 'select=generic_name,brand_name,used_for&order=generic_name&limit=' + limit + '&offset=' + offset;
  if (safe) p += '&or=(generic_name.ilike.*' + encodeURIComponent(safe) + '*,brand_name.ilike.*' + encodeURIComponent(safe) + '*)';
  const res = await medicinesQuery(p);
  return withTotal ? res : res.rows;
};
