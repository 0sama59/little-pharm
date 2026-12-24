const $ = id => document.getElementById(id);
const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;

/* ---------- the room: one dose, from 7:59 to taken or missed ---------- */
const room = $('room');
let timers = [];
const later = (fn, ms) => timers.push(setTimeout(fn, calm ? 0 : ms));

function setClock(h, m) {
  $('hourHand').style.transform = `rotate(${(h % 12) * 30 + m / 2}deg)`;
  $('minuteHand').style.transform = `rotate(${m * 6}deg)`;
  $('clockText').textContent = h + ':' + String(m).padStart(2, '0');
}
function go(state, text) {
  room.dataset.state = state;
  $('caption').textContent = text;
  const here = state === 'here', over = state === 'taken' || state === 'missed';
  $('take').hidden = $('ignore').hidden = over;
  $('take').disabled = $('ignore').disabled = !here;
  $('replay').hidden = !over;
}
function play() {
  timers.forEach(clearTimeout); timers = [];
  setClock(7, 59);
  go('idle', 'It’s almost 8:00. Time for the medicine in box 1.');
  later(() => { setClock(8, 0); go('due', 'It’s 8:00. Box 1 lights up green and Habba beeps.'); }, 1500);
  later(() => go('here', 'The light stays on until it’s taken. What do you do?'), 4000);
}
function end(state, text) {
  const focused = document.activeElement === $('take') || document.activeElement === $('ignore');
  go(state, text);
  if (focused) $('replay').focus();
}
$('take').onclick = () => end('taken', 'Taken. The light goes off until the next dose.');
$('ignore').onclick = () => { setClock(8, 30); end('missed', 'Half an hour later, the caregiver gets a message.'); };
$('replay').onclick = play;

// The prototype's real rhythm: beep-beep-beep, pause.
let audio;
$('beep').onclick = () => {
  audio = audio || new (window.AudioContext || window.webkitAudioContext)();
  audio.resume();
  for (let round = 0; round < 2; round++) for (let i = 0; i < 3; i++) {
    const t = audio.currentTime + 0.05 + round * 1.15 + i * 0.25, o = audio.createOscillator(), g = audio.createGain();
    o.type = 'square'; o.frequency.value = 2300;
    g.gain.setValueAtTime(0.05, t); g.gain.setValueAtTime(0, t + 0.15);
    o.connect(g).connect(audio.destination); o.start(t); o.stop(t + 0.16);
  }
};

/* ---------- blister pack: 14 doses, half of them missed ---------- */
const missed = new Set([2, 3, 6, 8, 9, 11, 12]);
$('pack').innerHTML = Array.from({ length: 14 }, (_, i) => `<i class="${missed.has(i) ? '' : 'gone'}"></i>`).join('');

/* ---------- capsule clicks shut when you reach it ---------- */
if (!calm && 'IntersectionObserver' in window) {
  $('capsule').classList.add('open');
  new IntersectionObserver((e, o) => { if (e[0].isIntersecting) { $('capsule').classList.remove('open'); o.disconnect(); } }, { threshold: 0.5 }).observe($('capsule'));
}

/* ---------- one-year calculator ---------- */
const PRICE = 199, PARTS = 142.5, PLAN = 5 * 12;
const usd = n => '$' + Math.round(n).toLocaleString('en-US');
function calc() {
  const robots = +$('robots').value, residents = +$('residents').value, sales = robots * PRICE + residents * PLAN;
  $('robotsOut').textContent = robots.toLocaleString('en-US');
  $('residentsOut').textContent = residents.toLocaleString('en-US');
  $('revenue').textContent = usd(sales);
  $('left').textContent = usd(sales - robots * PARTS);
}
$('robots').oninput = $('residents').oninput = calc; calc();

document.querySelectorAll('.menu a').forEach(a => a.onclick = () => a.closest('details').open = false);
play();
