// Shared by every page: small helpers, log out, the bottom message and the "are you sure" box.
const $ = id => document.getElementById(id);

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

// "20:30" -> "8:30 PM" or "20:30", the same way this device's time picker shows it.
function clock(t) {
  const [h, m] = t.split(':').map(Number);
  return new Date(2000, 0, 1, h, m).toLocaleTimeString(undefined, {hour:'numeric', minute:'2-digit'});
}

let toastTimer;
const toastBox = document.createElement('div');
toastBox.setAttribute('role', 'status');
document.body.appendChild(toastBox);
function toast(text) {
  toastBox.className = 'toast'; toastBox.textContent = text;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toastBox.className = ''; toastBox.textContent = ''; }, 4000);
}

// Resolves to true only if the red button is pressed (Escape and Cancel both mean no).
function ask(title, text, yes) {
  return new Promise(done => {
    const d = document.createElement('dialog');
    d.setAttribute('aria-labelledby', 'askTitle');
    d.innerHTML = '<form method="dialog"><h2 id="askTitle">' + esc(title) + '</h2><p>' + esc(text) + '</p>' +
      '<div class="actions"><button class="ghost" value="no" autofocus>Cancel</button>' +
      '<button class="danger" value="yes">' + esc(yes) + '</button></div></form>';
    d.addEventListener('close', () => { d.remove(); done(d.returnValue === 'yes'); });
    document.body.appendChild(d);
    d.showModal();
  });
}

if ($('out')) $('out').onclick = async () => {
  try { await fetch('/logout', {method:'POST'}); location = '/login'; }
  catch (_) { toast("Can't reach the Pi, so you are still logged in."); }
};
