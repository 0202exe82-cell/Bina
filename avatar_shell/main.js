// Оболочка аватара Бины: по прозрачному окну на каждый монитор, клики проходят насквозь везде, кроме самой Бины.
// Запускает Бина: electron.exe avatar_shell --bina-port=PORT. Закрывается сама, когда Бина перестаёт отвечать.
const { app, BrowserWindow, screen } = require('electron');
const http = require('http');

const PORT = Number((process.argv.find((a) => a.startsWith('--bina-port=')) || '').split('=')[1]) || 0;
const BASE = `http://127.0.0.1:${PORT}`;
const TITLE = 'Бина — аватар';
app.commandLine.appendSwitch('disable-features', 'CalculateNativeWinOcclusion');   // не «усыплять» окна поверх всех
app.commandLine.appendSwitch('autoplay-policy', 'no-user-gesture-required');

if (!PORT || !app.requestSingleInstanceLock()) app.exit(0);

function getJSON(path) {
  return new Promise((resolve, reject) => {
    const req = http.get(BASE + path, { timeout: 3000 }, (res) => {
      let buf = '';
      res.setEncoding('utf8');
      res.on('data', (c) => { buf += c; });
      res.on('end', () => { try { resolve(JSON.parse(buf)); } catch (e) { reject(e); } });
    });
    req.on('timeout', () => req.destroy(new Error('timeout')));
    req.on('error', reject);
  });
}

let wins = [];          // [{win, mon, through}]
let layoutKey = '';
let visible = true;
let failures = 0;

function sortedDisplays() {
  const primary = screen.getPrimaryDisplay().id;
  return screen.getAllDisplays().slice()
    .sort((a, b) => (a.id !== primary) - (b.id !== primary) || a.bounds.x - b.bounds.x || a.bounds.y - b.bounds.y);
}

function closeAll() {
  for (const w of wins) if (!w.win.isDestroyed()) w.win.destroy();
  wins = [];
}

function build(monitors) {
  closeAll();
  const displays = sortedDisplays();
  const n = Math.min(displays.length, monitors.length) || 1;
  for (let i = 0; i < n; i++) {
    const d = displays[i], mon = monitors[i] ? monitors[i].id : '';
    const win = new BrowserWindow({
      ...d.bounds, title: `${TITLE} ${i + 1}`, show: false, transparent: true, frame: false, resizable: false,
      movable: false, minimizable: false, maximizable: false, fullscreenable: false, skipTaskbar: true,
      hasShadow: false, alwaysOnTop: true, backgroundColor: '#00000000', thickFrame: false, roundedCorners: false,
      webPreferences: { backgroundThrottling: false, spellcheck: false },
    });
    win.on('page-title-updated', (e) => e.preventDefault());   // заголовок окна по нему Бина узнаёт своё окно
    win.setAlwaysOnTop(true, 'screen-saver');
    win.setIgnoreMouseEvents(true, { forward: true });
    win.setBounds(d.bounds);
    win.loadURL(`${BASE}/avatar?mon=${encodeURIComponent(mon)}`);
    win.once('ready-to-show', () => { if (visible) win.showInactive(); win.setBounds(d.bounds); });
    wins.push({ win, mon, through: true });
  }
}

// раз в 2 с: Бина жива? мониторы те же? показать или спрятать?
async function heartbeat() {
  try {
    const s = await getJSON('/api/avatar/shell');
    failures = 0;
    const ds = sortedDisplays().map((d) => `${d.id}:${d.bounds.x},${d.bounds.y},${d.bounds.width},${d.bounds.height}`);
    const key = JSON.stringify([ds, (s.monitors || []).map((m) => m.id)]);
    if (key !== layoutKey) { layoutKey = key; build(s.monitors || []); }
    if (!s.enabled) { app.quit(); return; }
    if (s.visible !== visible) {
      visible = s.visible;
      for (const w of wins) if (!w.win.isDestroyed()) (visible ? w.win.showInactive() : w.win.hide());
    }
  } catch (e) {
    if (++failures >= 3) { app.quit(); return; }    // Бина закрылась
  }
  setTimeout(heartbeat, 2000);
}

// 30 раз в секунду: мышь над Биной (или её тащат, или открыто окошко «Написать») — окно ловит мышь
let checking = false;
async function hitTest() {
  if (checking) return;
  checking = true;
  const p = screen.getCursorScreenPoint();
  for (const w of wins) {
    if (w.win.isDestroyed() || !w.win.isVisible()) continue;
    const b = w.win.getBounds();
    const inside = p.x >= b.x && p.x < b.x + b.width && p.y >= b.y && p.y < b.y + b.height;
    let hit = false;
    try {
      hit = await w.win.webContents.executeJavaScript(
        `window.__hit ? window.__hit(${p.x - b.x}, ${p.y - b.y}, ${inside}) : false`, false);
    } catch (e) { hit = false; }
    if (!!hit === w.through) {
      w.through = !hit;
      w.win.setIgnoreMouseEvents(w.through, { forward: true });
    }
  }
  checking = false;
}

app.whenReady().then(() => {
  heartbeat();
  setInterval(hitTest, 33);
  screen.on('display-added', () => { layoutKey = ''; });
  screen.on('display-removed', () => { layoutKey = ''; });
  screen.on('display-metrics-changed', () => { layoutKey = ''; });
});
app.on('window-all-closed', () => { /* окна пересоздаются при смене мониторов — не выходим */ });
