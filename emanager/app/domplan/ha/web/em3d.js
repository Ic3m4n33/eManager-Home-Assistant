// =====================================================================================================
// eManager – makieta 3D domu (0.34.0)
//
// Dom jako mała, matowa makieta na kafelku (rzut izometryczny, Three.js / WebGL). Kolory są stonowane –
// jedyne mocne kolory w scenie to energia: panele żarzą się, gdy produkują, okna świecą przy zużyciu,
// bateria pokazuje poziom, a przewodami płynie światło w prawdziwym kierunku (szybciej przy większej mocy).
// Słońce i księżyc wędrują po łuku nad makietą według pory dnia. Obracanie palcem / myszą (w granicach).
//
// Moduł nie zna logiki aplikacji: dostaje stan (moce, %, czas) i rysuje. Liczby pokazuje strona pod sceną.
// Gdy WebGL nie działa – mount() rzuca wyjątek; gdy przeglądarka zabierze grafikę – woła onLost().
// Aplikacja próbuje wtedy od nowa, a dopiero po kilku nieudanych próbach pokazuje schemat 2D.
// =====================================================================================================
import * as THREE from "three";
import { OrbitControls } from "./vendor/controls/OrbitControls.js";
import { EffectComposer } from "./vendor/postprocessing/EffectComposer.js";
import { RenderPass } from "./vendor/postprocessing/RenderPass.js";
import { UnrealBloomPass } from "./vendor/postprocessing/UnrealBloomPass.js";
import { OutputPass } from "./vendor/postprocessing/OutputPass.js";
import { ShaderPass } from "./vendor/postprocessing/ShaderPass.js";
import { RoomEnvironment } from "./vendor/environments/RoomEnvironment.js";

const COL = { sun: 0xffb938, batt: 0x3ee6a8, grid: 0xff6b7a, export: 0x4fd1e8, home: 0x7cc4ff };
const REDUCED = matchMedia("(prefers-reduced-motion: reduce)").matches;
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const lerp = (a, b, t) => a + (b - a) * t;
const P = (x, y, z) => new THREE.Vector3(x, y, z);
const mat = (color, o = {}) => new THREE.MeshStandardMaterial({ color, roughness: .92, metalness: 0, ...o });

// ---- tekstury rysowane w kodzie (tynk, dachówka, trawa, płyty, ogniwa paneli) – bez plików z sieci ----
function rng(seed) { let s = seed >>> 0; return () => ((s = (s * 1664525 + 1013904223) >>> 0) / 4294967296); }
function canvasTex(w, h, draw, rx = 1, ry = 1) {
  const c = document.createElement("canvas"); c.width = w; c.height = h; draw(c.getContext("2d"), w, h);
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.repeat.set(rx, ry); t.anisotropy = 4; return t;
}
const noise = (g, w, h, n, a, seed, col = "0,0,0") => { const r = rng(seed); for (let i = 0; i < n; i++) {
  g.fillStyle = `rgba(${col},${a * r()})`; g.fillRect(r() * w, r() * h, 1 + r() * 2, 1 + r() * 2); } };
const TEX = {
  wall: (rx, ry) => canvasTex(256, 256, (g, w, h) => { g.fillStyle = "#eceae4"; g.fillRect(0, 0, w, h); noise(g, w, h, 5000, .06, 1); noise(g, w, h, 1500, .08, 2, "255,255,255"); }, rx, ry),
  roof: (rx, ry) => canvasTex(512, 512, (g, w, h) => {                       // łupek: rzędy z przesunięciem
    const r = rng(7), rows = 10, cols = 8, th = h / rows, tw = w / cols; g.fillStyle = "#1e242e"; g.fillRect(0, 0, w, h);
    for (let y = 0; y < rows; y++) for (let x = -1; x < cols + 1; x++) { const v = 52 + r() * 22, off = (y % 2) * tw / 2;
      g.fillStyle = `rgb(${v - 6},${v},${v + 12})`; g.fillRect(x * tw + off + 2, y * th + 2, tw - 4, th - 3);
      g.fillStyle = "rgba(0,0,0,.25)"; g.fillRect(x * tw + off + 2, y * th + th - 6, tw - 4, 4); } noise(g, w, h, 4000, .12, 8); }, rx, ry),
  grass: (rx, ry) => canvasTex(512, 512, (g, w, h) => { g.fillStyle = "#5d8f62"; g.fillRect(0, 0, w, h);
    const r = rng(3); for (let i = 0; i < 90; i++) { const x = r() * w, y = r() * h, rad = 20 + r() * 60, gr = g.createRadialGradient(x, y, 0, x, y, rad);
      gr.addColorStop(0, r() > .5 ? "rgba(120,170,105,.35)" : "rgba(60,110,70,.35)"); gr.addColorStop(1, "rgba(0,0,0,0)"); g.fillStyle = gr; g.fillRect(x - rad, y - rad, rad * 2, rad * 2); }
    noise(g, w, h, 14000, .18, 4, "30,70,35"); noise(g, w, h, 8000, .16, 5, "170,210,140"); }, rx, ry),
  paving: (rx, ry) => canvasTex(256, 256, (g, w, h) => { g.fillStyle = "#8d877d"; g.fillRect(0, 0, w, h); const r = rng(9);
    for (let y = 0; y < 4; y++) for (let x = 0; x < 2; x++) { const v = 200 + r() * 25; g.fillStyle = `rgb(${v},${v - 6},${v - 16})`; g.fillRect(x * 128 + 4, y * 64 + 4, 120, 56); }
    noise(g, w, h, 3000, .12, 10); }, rx, ry),
  cells: () => canvasTex(256, 512, (g, w, h) => {                            // ogniwa panelu: 6 × 10, szyny, rama
    g.fillStyle = "#c9d2de"; g.fillRect(0, 0, w, h); const cw = (w - 16) / 6, ch = (h - 16) / 10;
    for (let y = 0; y < 10; y++) for (let x = 0; x < 6; x++) { const gx = 8 + x * cw, gy = 8 + y * ch, gr = g.createLinearGradient(gx, gy, gx + cw, gy + ch);
      gr.addColorStop(0, "#1b2d55"); gr.addColorStop(1, "#0d1a38"); g.fillStyle = gr; g.fillRect(gx + 1.5, gy + 1.5, cw - 3, ch - 3);
      g.fillStyle = "rgba(190,205,230,.35)"; g.fillRect(gx + cw * .33, gy + 1.5, 1, ch - 3); g.fillRect(gx + cw * .66, gy + 1.5, 1, ch - 3); } }),
};

// zaokrąglony prostokąt (kafelek, okna)
function rounded(w, h, r) {
  const s = new THREE.Shape(), x = -w / 2, y = -h / 2;
  s.moveTo(x + r, y); s.lineTo(x + w - r, y); s.quadraticCurveTo(x + w, y, x + w, y + r);
  s.lineTo(x + w, y + h - r); s.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
  s.lineTo(x + r, y + h); s.quadraticCurveTo(x, y + h, x, y + h - r);
  s.lineTo(x, y + r); s.quadraticCurveTo(x, y, x + r, y); return s;
}

// pora dnia: 0..1 między wschodem a zachodem (poza – noc)
function dayPhase(now, rise, set) {
  const p = (now - rise) / (set - rise), up = p > 0 && p < 1;
  const dusk = up ? clamp(1 - Math.min(p, 1 - p) / .14, 0, 1) : 0;
  return { p, up, dusk, high: up ? Math.sin(Math.PI * p) : 0 };
}

export function mount(host, onLost) {
  const canvas = document.createElement("canvas");
  canvas.className = "h3d-canvas";
  host.prepend(canvas);
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
  if (!renderer.getContext()) throw new Error("WebGL niedostępny");
  renderer.setPixelRatio(Math.min(devicePixelRatio || 1, 2));
  renderer.setClearColor(0x0b1124, 1);
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.15;

  const scene = new THREE.Scene();
  // studyjne odbicia (panele, bateria, auto lśnią) – oświetlenie otoczenia z wirtualnego pokoju, bez zdjęć z sieci
  const pmrem = new THREE.PMREMGenerator(renderer);
  scene.environment = pmrem.fromScene(new RoomEnvironment(), .04).texture;
  scene.environmentIntensity = .3;
  // tło sceny: miękki gradient nieba (w scenie, żeby poświata działała na pełnym obrazie)
  const bgCv = document.createElement("canvas"); bgCv.width = 512; bgCv.height = 512;
  const bgTex = new THREE.CanvasTexture(bgCv); bgTex.colorSpace = THREE.SRGBColorSpace; scene.background = bgTex;
  let bgKey = "";
  function paintBg(stops) {
    const k = stops.join(); if (k === bgKey) return; bgKey = k;
    const g = bgCv.getContext("2d"), r = g.createRadialGradient(256, -60, 20, 256, 40, 620);
    r.addColorStop(0, stops[0]); r.addColorStop(.45, stops[1]); r.addColorStop(1, stops[2]);
    g.fillStyle = r; g.fillRect(0, 0, 512, 512); bgTex.needsUpdate = true;
  }
  // rzut izometryczny (kamera ortograficzna) – makieta zawsze w całości, bez zniekształceń perspektywy
  const camera = new THREE.OrthographicCamera(-10, 10, 10, -10, .1, 300);
  const TARGET = P(.6, 3.0, .4);
  // widok stały, od frontu (lekko z lewej i z góry – widać baterie na lewej ścianie): cały dom, garaż, bateria, słup i urządzenia w kadrze; makieta się nie obraca
  camera.position.copy(TARGET).add(P(-14, 21, 40));
  const controls = new OrbitControls(camera, canvas);
  controls.target.copy(TARGET); controls.enabled = false; controls.enableDamping = false; controls.update();
  canvas.style.touchAction = "auto";                               // przewijanie strony palcem po makiecie działa normalnie

  // światło: miękkie otoczenie + jedno kierunkowe (słońce / księżyc) z miękkim cieniem
  const hemi = new THREE.HemisphereLight(0xdfe8ff, 0x3a4250, 1.1); scene.add(hemi);
  const key = new THREE.DirectionalLight(0xffffff, 2);
  key.castShadow = true; key.shadow.mapSize.set(2048, 2048);
  Object.assign(key.shadow.camera, { left: -16, right: 16, top: 16, bottom: -16, near: 1, far: 90 });
  key.shadow.bias = -.0005; key.shadow.normalBias = .02; key.shadow.radius = 4;
  scene.add(key, key.target);

  // ---- kafelek (podstawa makiety) ----
  const TW = 24, TD = 17, TH = 1.4;
  const tileG = new THREE.ExtrudeGeometry(rounded(TW, TD, 1.6), { depth: TH, bevelEnabled: true, bevelSize: .25, bevelThickness: .25, bevelSegments: 3, curveSegments: 16 });
  tileG.rotateX(-Math.PI / 2); tileG.translate(0, -TH - .25, 0);
  const tileTopM = mat(0xffffff, { map: canvasTex(512, 512, (g, w, h) => { g.fillStyle = "#9a9ea4"; g.fillRect(0, 0, w, h); noise(g, w, h, 30000, .06, 41); }, 3, 2), roughness: .9 }), tileSideM = mat(0x1d1f23, { roughness: .8 });
  const tile = new THREE.Mesh(tileG, [tileTopM, tileSideM]); tile.receiveShadow = true; scene.add(tile);

  // ---- DOM w stylu „georgiańskim”: czerwona cegła, kamienne narożniki, białe okna, łukowe okna na parterze, ganek z balkonem,
  //      dwa kominy, panele w dwóch rzędach, osobny garaż z białą bramą, żwirowy podjazd. (Przykładowy dom – nie konkretny adres.)
  const add = (geo, m, x, y, z, parent, rot) => { const o = new THREE.Mesh(geo, m); o.position.set(x, y, z); if (rot) o.rotation.set(...rot);
    o.castShadow = o.receiveShadow = true; (parent || house).add(o); return o; };
  const brickTex = (rx, ry) => canvasTex(512, 512, (g, w, h) => {              // cegła: rzędy z przesunięciem, zaprawa
    const r = rng(21), rows = 16, cols = 8, bh = h / rows, bw = w / cols; g.fillStyle = "#cdbfae"; g.fillRect(0, 0, w, h);
    for (let y = 0; y < rows; y++) for (let x = -1; x < cols + 1; x++) { const off = (y % 2) * bw / 2, v = r();
      g.fillStyle = `rgb(${150 + v * 45 | 0},${70 + v * 28 | 0},${52 + v * 18 | 0})`; g.fillRect(x * bw + off + 2, y * bh + 2, bw - 4, bh - 4); }
    noise(g, w, h, 9000, .14, 22); }, rx, ry);
  const stoneM = mat(0xcfc6b4, { roughness: .9 }), trimM = mat(0xf7f7f5, { roughness: .45 }), ironM = mat(0x1a1d24, { roughness: .5, metalness: .6 });
  const wallM = mat(0xffffff, { map: brickTex(5, 3), roughness: .92 });
  const roofTex = TEX.roof(5, 2.4);
  const roofM = mat(0x9aa0aa, { map: roofTex, bumpMap: roofTex, bumpScale: 1.2, roughness: .6 });
  const winM = new THREE.MeshStandardMaterial({ color: 0x2a3446, roughness: .12, metalness: .5, emissive: new THREE.Color(0xffc477), emissiveIntensity: 0 });

  const house = new THREE.Group(); house.position.set(-2.4, 0, -1.4); scene.add(house);
  const HW = 10, HD = 6.6, HH = 5.8, RISE = 2.3, half = HD / 2, slope = Math.atan2(RISE, half);
  add(new THREE.BoxGeometry(HW, HH, HD), wallM, 0, HH / 2, 0);
  const gs = new THREE.Shape(); gs.moveTo(-half, 0); gs.lineTo(0, RISE); gs.lineTo(half, 0); gs.lineTo(-half, 0);
  const gable = add(new THREE.ExtrudeGeometry(gs, { depth: HW, bevelEnabled: false }), wallM, -HW / 2, HH, 0, house, [0, Math.PI / 2, 0]);
  const RL = Math.hypot(RISE, half) + .55, RT = .26;
  [1, -1].forEach((s) => { const mid = RL / 2 - .3;
    add(new THREE.BoxGeometry(HW + .7, RT, RL), roofM, 0, HH + RISE - Math.sin(slope) * mid + RT * .55, s * Math.cos(slope) * mid, house, [s * slope, 0, 0]); });
  add(new THREE.BoxGeometry(HW + .75, .22, .42), roofM, 0, HH + RISE + .3, 0);
  add(new THREE.BoxGeometry(HW + .3, .32, HD + .3), trimM, 0, HH - .1, 0);                                // biała podbitka pod okapem
  add(new THREE.BoxGeometry(HW + .06, .4, HD + .06), stoneM, 0, .2, 0);                                  // cokół
  add(new THREE.BoxGeometry(HW + .1, .22, HD + .1), stoneM, 0, 2.95, 0);                                 // gzyms między piętrami
  // kamienne narożniki (na zmianę dłuższe i krótsze bloki)
  [[-1, 1], [1, 1], [-1, -1], [1, -1]].forEach(([sx, sz]) => { for (let i = 0; i < 12; i++) { const L = i % 2 ? .42 : .62;
    add(new THREE.BoxGeometry(sx * sz > 0 ? L : .14, .34, sx * sz > 0 ? .14 : L), stoneM, sx * (HW / 2 - (sx * sz > 0 ? L / 2 - .06 : -.02)), .6 + i * .44, sz * (half + .02)); } });
  // kominy: lewy na szczycie, prawy wysoki przy ścianie szczytowej
  add(new THREE.BoxGeometry(1.1, 2.0, .9), wallM, -HW / 2 + .8, HH + RISE + .2, 0);
  add(new THREE.BoxGeometry(1.25, .14, 1.05), stoneM, -HW / 2 + .8, HH + RISE + 1.25, 0);
  add(new THREE.BoxGeometry(1.1, HH + RISE + 1.6, 1.3), wallM, HW / 2 + .55, (HH + RISE + 1.6) / 2, -.2);
  add(new THREE.BoxGeometry(1.25, .14, 1.45), stoneM, HW / 2 + .55, HH + RISE + 1.65, -.2);
  // okno z białą ramą, szprosami (okno przesuwne) i kamiennym parapetem
  const winRect = (x, y, w, h) => { const z = half + .02;
    add(new THREE.BoxGeometry(w, h, .05), winM, x, y, z);
    [[0, h / 2 + .05, w + .2, .1], [0, -h / 2 - .05, w + .2, .1], [-w / 2 - .05, 0, .1, h], [w / 2 + .05, 0, .1, h], [0, h * .08, w, .07]].forEach(([dx, dy, ww, hh]) =>
      add(new THREE.BoxGeometry(ww, hh, .1), trimM, x + dx, y + dy, z + .04));
    for (let k = 1; k < 3; k++) add(new THREE.BoxGeometry(.035, h * .42, .07), trimM, x - w / 2 + w * k / 3, y + h * .3, z + .05);
    add(new THREE.BoxGeometry(w + .45, .12, .28), stoneM, x, y - h / 2 - .14, z + .1); };
  // łukowe okno parteru z ceglanym łukiem
  const arch = (x, y, w, h) => { const z = half + .02, s = new THREE.Shape(), r = w / 2;
    s.moveTo(-r, -h / 2); s.lineTo(r, -h / 2); s.lineTo(r, h / 2 - r); s.absarc(0, h / 2 - r, r, 0, Math.PI, false); s.lineTo(-r, -h / 2);
    const fr = add(new THREE.ExtrudeGeometry(s, { depth: .06, bevelEnabled: true, bevelSize: .09, bevelThickness: .03, bevelSegments: 1 }), trimM, x, y, z);
    const gl = add(new THREE.ShapeGeometry(s), winM, x, y, z + .1); gl.scale.set(.9, .94, 1);
    add(new THREE.BoxGeometry(w, .07, .08), trimM, x, y + h * .05, z + .12); add(new THREE.BoxGeometry(.05, h * .9, .08), trimM, x, y - .05, z + .12);
    add(new THREE.TorusGeometry(r + .16, .12, 6, 18, Math.PI), mat(0x9a4d3c, { roughness: .9 }), x, y + h / 2 - r, z + .04);
    add(new THREE.BoxGeometry(w + .45, .12, .28), stoneM, x, y - h / 2 - .1, z + .1); };
  // fasada symetryczna: drzwi na środku, nad gankiem mniejsze okno, po bokach po dwa okna na każdym piętrze
  [[-3.75, 1.05], [-2.05, 1.05], [0, .8], [2.05, 1.05], [3.75, 1.05]].forEach(([x, w]) => winRect(x, 4.45, w, 1.35));
  [-3.75, -2.25, 2.25, 3.75].forEach((x) => arch(x, 1.55, .95, 2.1));
  // drzwi z doświetlami i ganek z kamiennymi kolumnami, nad nim balkon z żeliwną balustradą
  const DX = 0;
  add(new THREE.BoxGeometry(.85, 2.25, .06), mat(0x1f2430, { roughness: .5 }), DX, 1.4, half + .03);
  [-.62, .62].forEach((o) => add(new THREE.BoxGeometry(.3, 2.25, .05), winM, DX + o, 1.4, half + .03));
  add(new THREE.BoxGeometry(1.75, 2.45, .08), trimM, DX, 1.4, half + .005);
  [-1.15, 1.15].forEach((o) => add(new THREE.BoxGeometry(.38, 2.6, .38), stoneM, DX + o, 1.5, half + .55));
  add(new THREE.BoxGeometry(2.9, .3, 1.05), stoneM, DX, 2.95, half + .45);
  const rail = new THREE.Group(); house.add(rail);
  add(new THREE.BoxGeometry(2.7, .05, .05), ironM, DX, 3.62, half + .9, rail); add(new THREE.BoxGeometry(2.7, .04, .04), ironM, DX, 3.15, half + .9, rail);
  for (let i = 0; i <= 6; i++) add(new THREE.BoxGeometry(.035, .5, .035), ironM, DX - 1.35 + i * .45, 3.38, half + .9, rail);
  [-1, 1].forEach((s) => add(new THREE.BoxGeometry(.035, .55, .035), ironM, DX + s * .45, 3.38, half + .9, rail, [0, 0, s * .8]));
  add(new THREE.BoxGeometry(1.4, .14, .7), stoneM, DX, .07, half + .5);                                     // stopień
  // rynny i rura spustowa
  const gutM = mat(0xeceff2, { roughness: .4, metalness: .2 });
  [1, -1].forEach((s) => add(new THREE.CylinderGeometry(.08, .08, HW + .6, 10), gutM, 0, HH + .02, s * (half + .45), house, [0, 0, Math.PI / 2]));
  add(new THREE.CylinderGeometry(.055, .055, HH, 8), gutM, HW / 2 - .1, HH / 2, half + .45);
  add(new THREE.BoxGeometry(.6, .6, .1), mat(0xdfe3e8), HW / 2 + 1.12, HH + 1.2, .3, house, [0, Math.PI / 2.6, 0]);        // talerz TV ;)

  // panele PV: 2 rzędy × 6 na przednim spadzie
  const cellTex = TEX.cells();
  const panelM = new THREE.MeshStandardMaterial({ color: 0xffffff, map: cellTex, roughness: .16, metalness: .55, emissive: new THREE.Color(COL.sun), emissiveMap: cellTex, emissiveIntensity: 0 });
  const pFrame = mat(0x22262e, { roughness: .4, metalness: .5 });
  // panele leżą dokładnie na płaszczyźnie przedniego spadu (ten sam środek i nachylenie co połać), wyśrodkowane na dachu
  const nrm = P(0, Math.cos(slope), Math.sin(slope)), down = P(0, -Math.sin(slope), Math.cos(slope));
  const rMid = RL / 2 - .3, roofC = P(0, HH + RISE - Math.sin(slope) * rMid + RT * .55, Math.cos(slope) * rMid);
  for (let r = 0; r < 2; r++) for (let c = 0; c < 6; c++) {
    const pnl = new THREE.Mesh(new THREE.BoxGeometry(1.38, .05, 1.26), [pFrame, pFrame, panelM, pFrame, pFrame, pFrame]);
    pnl.position.copy(roofC).addScaledVector(nrm, RT / 2 + .05).addScaledVector(down, (r - .5) * 1.34 + .1);
    pnl.position.x = (c - 2.5) * 1.44;
    pnl.rotation.x = slope; pnl.castShadow = true; house.add(pnl);
  }

  // ---- GARAŻ: osobny, szczyt od frontu, biała brama roletowa; ładowarka auta (wallbox) na ścianie obok bramy ----
  const gar = new THREE.Group(); gar.position.set(7.8, 0, -1.4); scene.add(gar);
  const GW = 5.6, GD = 6, GH = 2.7, GR = 1.7;
  add(new THREE.BoxGeometry(GW, GH, GD), wallM, 0, GH / 2, 0, gar);
  const gg = new THREE.Shape(); gg.moveTo(-GW / 2, 0); gg.lineTo(0, GR); gg.lineTo(GW / 2, 0); gg.lineTo(-GW / 2, 0);
  add(new THREE.ExtrudeGeometry(gg, { depth: GD, bevelEnabled: false }), wallM, 0, GH, -GD / 2, gar);
  const gsl = Math.atan2(GR, GW / 2), GL = Math.hypot(GR, GW / 2) + .4;
  [1, -1].forEach((s) => { const mid = GL / 2 - .25;
    add(new THREE.BoxGeometry(GL, .2, GD + .5), roofM, s * Math.cos(gsl) * mid, GH + GR - Math.sin(gsl) * mid + .12, 0, gar, [0, 0, -s * gsl]); });
  const slats = canvasTex(64, 256, (g, w, h) => { g.fillStyle = "#f4f5f6"; g.fillRect(0, 0, w, h); g.fillStyle = "rgba(0,0,0,.09)"; for (let y = 0; y < h; y += 8) g.fillRect(0, y, w, 2); });
  add(new THREE.BoxGeometry(3.6, 2.1, .06), mat(0xffffff, { map: slats, roughness: .4 }), -.3, 1.05, GD / 2 + .03, gar);
  [[-1, 1], [1, 1]].forEach(([sx]) => { for (let i = 0; i < 6; i++) add(new THREE.BoxGeometry(.42, .3, .14), stoneM, sx * (GW / 2 - .19), .3 + i * .42, GD / 2 + .02, gar); });
  // boczne wejście do garażu: drzwi z szybką w lewej ścianie, bliżej frontu (za nimi, na tej samej ścianie, miejsce na pompę ciepła)
  const sd = new THREE.Group(); sd.position.set(-GW / 2, 0, GD / 2 - 1.15); sd.rotation.y = -Math.PI / 2; gar.add(sd);
  add(new THREE.BoxGeometry(1.2, 2.2, .06), trimM, 0, 1.1, .02, sd);
  add(new THREE.BoxGeometry(.98, 2.04, .06), mat(0x1f2430, { roughness: .5 }), 0, 1.06, .05, sd);
  add(new THREE.BoxGeometry(.58, .62, .03), mat(0x8fa3b8, { roughness: .15, metalness: .3 }), 0, 1.55, .08, sd);
  add(new THREE.BoxGeometry(.06, .18, .06), mat(0xc9ced6, { metalness: .8, roughness: .3 }), -.36, 1.02, .1, sd);
  add(new THREE.BoxGeometry(1.25, .08, .5), stoneM, 0, .04, .25, sd);
  // ładowarka auta (mały wallbox) – na froncie garażu, po prawej od bramy: biały zaokrąglony front, gniazdo,
  //   świecący pierścień (jasny przy ładowaniu); od dołu szara rurka z zasilaniem schodzi do ziemi
  const wbX = gar.position.x + 1.95, wbZ = gar.position.z + GD / 2 + .02;
  const wbBody = add(new THREE.ExtrudeGeometry(rounded(.36, .5, .08), { depth: .1, bevelEnabled: true, bevelSize: .025, bevelThickness: .025, bevelSegments: 2, curveSegments: 8 }),
    mat(0xf4f6f9, { roughness: .3 }), wbX, 1.27, wbZ + .02, scene);
  add(new THREE.CylinderGeometry(.075, .075, .04, 20), mat(0x1a1d24, { roughness: .5 }), wbX, 1.24, wbZ + .16, scene, [Math.PI / 2, 0, 0]);
  const wbLedM = new THREE.MeshBasicMaterial({ color: new THREE.Color(0x7c9bff).multiplyScalar(.35), toneMapped: false });
  add(new THREE.TorusGeometry(.1, .014, 8, 28), wbLedM, wbX, 1.24, wbZ + .17, scene);
  add(new THREE.BoxGeometry(.12, .02, .01), mat(0x9aa3b0), wbX, 1.47, wbZ + .16, scene);
  const condM = mat(0xb9bec6, { roughness: .5 });
  add(new THREE.CylinderGeometry(.03, .03, 1.0, 8), condM, wbX + .12, .55, wbZ + .06, scene);
  const WALLBOX = P(wbX, 1.32, wbZ + .2), WB_LOW = P(wbX - .08, 1.05, wbZ + .1), WB_IN = P(wbX + .12, .08, wbZ + .1);

  // ---- bateria (2 moduły) i falownik: na lewej ścianie szczytowej domu, w połowie jej długości ----
  const batt = new THREE.Group(); batt.position.set(house.position.x - HW / 2 - .27, 0, house.position.z + .25); batt.rotation.y = -Math.PI / 2; scene.add(batt);
  add(new THREE.BoxGeometry(1.9, .08, .8), stoneM, -.25, .04, .1, batt);                                  // betonowa podstawa
  [-.45, .45].forEach((x) => { add(new THREE.BoxGeometry(.8, 1.7, .5), mat(0xf4f6f9, { roughness: .45 }), x - .25, .93, 0, batt);
    add(new THREE.BoxGeometry(.8, .04, .52), mat(0xd9dde3), x - .25, 1.2, 0, batt); });
  add(new THREE.BoxGeometry(.24, 1.4, .02), mat(0x1a2233), -.7, .95, .26, batt);
  const lvlM = new THREE.MeshBasicMaterial({ color: new THREE.Color(COL.batt).multiplyScalar(1.3), toneMapped: false });
  const lvl = new THREE.Mesh(new THREE.BoxGeometry(.18, 1, .02), lvlM); lvl.position.set(-.7, .2, .28); batt.add(lvl);
  // falownik na ścianie nad bateriami (z zieloną lampką)
  add(new THREE.BoxGeometry(1.1, .75, .4), mat(0xeceff2, { roughness: .4 }), -.25, 2.17, -.03, batt);
  add(new THREE.BoxGeometry(.6, .06, .02), new THREE.MeshBasicMaterial({ color: 0x3ee6a8, toneMapped: false }), -.25, 2.35, .18, batt);

  // ---- słup sieci z tyłu działki i przewód do domu ----
  const poleM = mat(0x6b5a48, { roughness: .9 });
  const pole = new THREE.Group(); pole.position.set(-10.6, 0, -.6); scene.add(pole);
  add(new THREE.CylinderGeometry(.13, .19, 8.2, 10), poleM, 0, 4.1, 0, pole);
  add(new THREE.BoxGeometry(2.2, .14, .14), poleM, 0, 7.7, 0, pole);
  [-.9, .9].forEach((s) => add(new THREE.CylinderGeometry(.08, .08, .3, 8), mat(0xdfe6ee), s, 7.9, 0, pole));
  const POLE_TOP = P(-9.7, 8.0, -.6), EAVE = P(house.position.x - HW / 2 - .1, HH + .1, house.position.z + .6);
  const sag = P(lerp(POLE_TOP.x, EAVE.x, .5), lerp(POLE_TOP.y, EAVE.y, .5) - .8, lerp(POLE_TOP.z, EAVE.z, .5));
  scene.add(new THREE.Mesh(new THREE.TubeGeometry(new THREE.QuadraticBezierCurve3(POLE_TOP, sag, EAVE), 40, .035, 6), mat(0x22262e)));

  // ---- otoczenie (jak makieta architektoniczna): betonowa płyta, jaśniejszy podjazd i ścieżka, trawniki, żywopłot i drzewa
  const slabTex = (base, seed) => canvasTex(512, 512, (g, w, h) => { g.fillStyle = base; g.fillRect(0, 0, w, h);
    noise(g, w, h, 18000, .05, seed); g.strokeStyle = "rgba(0,0,0,.18)"; g.lineWidth = 2;
    for (let i = 1; i < 4; i++) { g.beginPath(); g.moveTo(0, i * h / 4); g.lineTo(w, i * h / 4); g.stroke(); } }, 1, 1);
  const gravelM = mat(0xffffff, { map: canvasTex(512, 512, (g, w, h) => { g.fillStyle = "#cbb98f"; g.fillRect(0, 0, w, h); noise(g, w, h, 40000, .16, 33); }, 2, 2), roughness: 1 });   // żwir
  const drive = add(new THREE.BoxGeometry(6.4, .05, 6.0), gravelM, gar.position.x, .03, gar.position.z + GD / 2 + 3.6, scene); drive.scale.z = 1.2;
  add(new THREE.BoxGeometry(1.6, .05, 3.6), mat(0xffffff, { map: slabTex("#b9bcc1", 32), roughness: .85 }), house.position.x + DX, .03, house.position.z + half + 2.6, scene);
  // zieleń (jak typowy ogródek przed domem na Wyspach): przed domem rabaty z korą pełne krzewów zamiast trawnika – kolumnowy iglak przy
  // drzwiach, kuliste krzewy pstre i złote, len nowozelandzki, płożący jałowiec przy chodniku; żwirowy podjazd z żywopłotem na granicy;
  // trawnik i drzewa za domem. Nic nie zasłania przewodów, ładowarki ani miejsc na urządzenia.
  const grassM = mat(0xffffff, { map: canvasTex(256, 256, (g, w, h) => { g.fillStyle = "#6f8f55"; g.fillRect(0, 0, w, h); noise(g, w, h, 9000, .09, 57); }, 4, 4), roughness: .95 });
  const mulchM = mat(0xffffff, { map: canvasTex(256, 256, (g, w, h) => { g.fillStyle = "#4a372a"; g.fillRect(0, 0, w, h); noise(g, w, h, 12000, .14, 58); }, 4, 4), roughness: 1 });
  const F = (c) => mat(c, { roughness: .9, flatShading: true });
  const leafM = F(0x4f6f3e), leafM2 = F(0x66874a), pineM = F(0x34532f), varM = F(0xa3b26e), goldM = F(0xc9c454), junM = F(0x4d6a57), flaxM = F(0x8b6448);
  const barkM = mat(0x5b4636, { roughness: .9 });
  const flat = (m, x0, x1, z0, z1, y = .03) => { const o = new THREE.Mesh(new THREE.ExtrudeGeometry(rounded(x1 - x0, z1 - z0, .45), { depth: .06, bevelEnabled: false }), m);
    o.rotation.x = -Math.PI / 2; o.position.set((x0 + x1) / 2, y, (z0 + z1) / 2); o.receiveShadow = true; scene.add(o); return o; };
  const hp = house.position.x + DX, fz = house.position.z + half;            // oś ścieżki i linia frontu domu
  flat(mulchM, -11.3, hp - 1.0, fz + .3, 7.9);                    // rabata z lewej ścieżki
  flat(mulchM, hp + 1.0, gar.position.x - 3.4, fz + .3, 7.9);     // rabata z prawej (do podjazdu)
  flat(grassM, -11.3, 3.9, -7.9, house.position.z - half - .45);  // trawnik za domem
  const blob = (r, m, x, y, z, sx = 1, sy = 1, sz = 1) => { const o = new THREE.Mesh(new THREE.IcosahedronGeometry(r, 1), m);
    o.position.set(x, y, z); o.scale.set(sx, sy, sz); o.castShadow = o.receiveShadow = true; scene.add(o); return o; };
  const bush = (x, z, r, m, h = 1) => { blob(r, m, x, r * h * .95, z, 1, h, 1); blob(r * .62, m, x + r * .45, r * h * 1.35, z - r * .2, 1, h, 1); };   // kulisty krzew z czubkiem
  const column = (x, z, r, h) => { blob(r, pineM, x, h * .5, z, 1, h / (2 * r), 1); blob(r * .7, pineM, x + .05, h * .9, z, 1, 1.5, 1); };          // kolumnowy iglak
  const flax = (x, z, k) => { for (let i = 0; i < 9; i++) { const a = i / 9 * Math.PI * 2, c = new THREE.Mesh(new THREE.ConeGeometry(.06 * k, 1.3 * k, 4), flaxM);
    c.position.set(x + Math.cos(a) * .18 * k, .6 * k, z + Math.sin(a) * .18 * k); c.rotation.set(Math.sin(a) * .5, 0, -Math.cos(a) * .5); c.castShadow = true; scene.add(c); } };
  const juniper = (x0, x1, z) => { for (let x = x0, i = 0; x <= x1; x += .5, i++) blob(.38, junM, x, .16, z + (i % 2) * .15, 1.3, .45, 1.1); };
  // lewa rabata: duży pstry krzew i ciemniejszy wysoki przy oknie, złoty krzew i len przy chodniku
  bush(hp - 2.7, fz + 1.2, .85, varM, 1.45); bush(hp - 4.3, fz + .9, .7, leafM, 1.7);
  bush(-10.3, 6.9, .5, goldM); flax(-8.7, 6.4, 1.4); bush(-6.9, 6.6, .55, leafM2); juniper(-6.0, -4.0, 7.2);
  bush(-7.2, 4.0, .6, leafM2); bush(-5.4, 5.3, .48, goldM); bush(-11.0, 3.2, .5, leafM);   // (miejsce na urządzenie przy -9.8 / 4.6 zostaje wolne)
  // prawa rabata: wysoki kolumnowy iglak przy drzwiach, kuliste krzewy, jałowiec przy chodniku
  column(hp + 1.4, fz + .75, .5, 3.1); bush(hp + 2.8, fz + 1.3, .8, leafM2); bush(hp + 4.7, fz + 1.6, .62, varM, 1.1); juniper(hp + 1.6, hp + 4.4, 7.1);
  bush(hp + 2.3, fz + 3.3, .48, varM); bush(hp + 5.2, fz + 3.8, .42, leafM);
  // żywopłot na granicy wzdłuż podjazdu i krzew przy garażu
  for (let z = 1.2, i = 0; z <= 7.4; z += .45, i++) blob(.42, i % 2 ? leafM : leafM2, 11.3, .45, z, 1, 1.15, 1);
  bush(11.0, gar.position.z + GD / 2 - .6, .7, leafM, 1.6);
  // drzewa za domem: liściaste i iglaste
  const tree = (x, z, k) => { const t = new THREE.Mesh(new THREE.CylinderGeometry(.13 * k, .19 * k, 1.8 * k, 8), barkM);
    t.position.set(x, .9 * k, z); t.castShadow = true; scene.add(t);
    [[0, 2.5, 0, 1.15], [-.6, 2.1, .25, .8], [.6, 2.2, -.2, .85], [.1, 2.0, .6, .75], [0, 3.1, 0, .75]].forEach(([dx, dy, dz, r], i) =>
      blob(r * k, i % 2 ? leafM2 : leafM, x + dx * k, dy * k, z + dz * k)); };
  const pine = (x, z, k) => { const t = new THREE.Mesh(new THREE.CylinderGeometry(.1 * k, .14 * k, .8 * k, 8), barkM); t.position.set(x, .4 * k, z); scene.add(t);
    [[1.1, 1.3, .7], [.85, 1.1, 1.5], [.6, .9, 2.2]].forEach(([r, h, y]) => { const c = new THREE.Mesh(new THREE.ConeGeometry(r * k, h * k, 9), pineM);
      c.position.set(x, y * k, z); c.castShadow = c.receiveShadow = true; scene.add(c); }); };
  tree(-10.6, -6.7, 1.15); pine(3.1, -6.8, 1.2);
  const lampM = new THREE.MeshBasicMaterial({ color: 0xffd9a0, toneMapped: false });
  // kinkiety przy drzwiach – nocą rzucają ciepłe światło na fasadę
  [-1, 1].forEach((s) => add(new THREE.BoxGeometry(.18, .3, .14), lampM, house.position.x + DX + s * 1.55, 2.35, house.position.z + half + .12, scene));
  // nocą ciepłe światło z okien i ganku pada na płytę przed domem
  const spill = [-3, 0, 3].map((x) => { const l = new THREE.PointLight(0xffb866, 0, 9, 1.6); l.position.set(house.position.x + x, 1.6, house.position.z + half + 1.2); scene.add(l); return l; });

  // ---- słońce / księżyc nad makietą ----
  const orbM = new THREE.MeshBasicMaterial({ color: 0xffd27a, toneMapped: false });
  const orb = new THREE.Mesh(new THREE.SphereGeometry(.75, 24, 16), orbM); scene.add(orb);
  const haloM = new THREE.SpriteMaterial({ map: haloTex(), color: 0xffc86a, transparent: true, opacity: .6, depthWrite: false, blending: THREE.AdditiveBlending });
  const halo = new THREE.Sprite(haloM); halo.scale.setScalar(5); scene.add(halo);

  // ---- POGODA z encji weather.* w HA: chmury, deszcz, śnieg, mgła, burza (0.36.14) ----
  // stan HA → rodzaj i zachmurzenie 0..1 (gdy encja podaje cloud_coverage, bierzemy liczbę)
  const WX = { sunny: ["jasno", .05], "clear-night": ["jasno", .05], partlycloudy: ["jasno", .45], cloudy: ["jasno", .9],
    windy: ["jasno", .4], "windy-variant": ["jasno", .6], exceptional: ["jasno", .9], fog: ["mgla", .85],
    rainy: ["deszcz", .9], pouring: ["ulewa", 1], hail: ["ulewa", 1], lightning: ["burza", .95], "lightning-rainy": ["burza", 1],
    snowy: ["snieg", .9], "snowy-rainy": ["deszcz_snieg", .95] };
  function wxOf(w) {
    if (!w || !w.stan) return { rodzaj: "jasno", c: 0, wiatr: 0 };
    const [rodzaj, c0] = WX[w.stan] || ["jasno", .3];
    const c = rodzaj === "jasno" && w.chmury != null ? clamp(w.chmury / 100, 0, 1) : c0;
    return { rodzaj, c, wiatr: clamp((w.wiatr || 0) / 40, 0, 1) };
  }
  // chmury: kłęby z kilku spłaszczonych kul, sunące powoli nad makietą (za domem, na wysokości słońca)
  const cloudM = new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 1, metalness: 0, transparent: true, opacity: .95, depthWrite: false });
  const puff = new THREE.SphereGeometry(1, 18, 12), clouds = [];
  for (let i = 0; i < 7; i++) {
    const g = new THREE.Group(), n = 5 + (i % 3);
    for (let k = 0; k < n; k++) { const m = new THREE.Mesh(puff, cloudM), r = .9 + ((i * 7 + k * 3) % 5) * .22;
      m.scale.set(r * 1.25, r * .72, r); m.position.set((k - n / 2) * 1.05, ((k * 5 + i) % 3) * .22 + (k % 2 ? .25 : 0), ((k * 3) % 2) * .5); g.add(m); }
    g.userData.v = .25 + (i % 4) * .08; g.visible = false; scene.add(g); clouds.push(g);
  }
  const CL_X = 15, cloudSpot = (g, i) => g.position.set(-CL_X + (i * 4.6 + 2.3) % (2 * CL_X), 7.2 + (i % 3) * .75, -6.5 - (i % 4) * 1.6);
  clouds.forEach(cloudSpot);
  // opady: krople (cienkie kreski) i płatki śniegu jako InstancedMesh w prostopadłościanie nad kafelkiem
  const PX = 12, PZ = 8.5, PY = 13, RAIN_N = 900, SNOW_N = 500;
  const rainM = new THREE.MeshBasicMaterial({ color: 0xbfd3ee, transparent: true, opacity: .55, depthWrite: false });
  const rain = new THREE.InstancedMesh(new THREE.BoxGeometry(.022, .55, .022), rainM, RAIN_N);
  const snowM = new THREE.MeshBasicMaterial({ color: 0xffffff, transparent: true, opacity: .9, depthWrite: false });
  const snow = new THREE.InstancedMesh(new THREE.SphereGeometry(.07, 6, 4), snowM, SNOW_N);
  [rain, snow].forEach((m) => { m.frustumCulled = false; m.count = 0; m.instanceMatrix.setUsage(THREE.DynamicDrawUsage); scene.add(m); });
  const rnd = (a, b) => a + Math.random() * (b - a);
  const rainP = Float32Array.from({ length: RAIN_N * 3 }, (_, i) => i % 3 === 1 ? rnd(0, PY) : rnd(-1, 1) * (i % 3 ? PZ : PX));
  const snowP = Float32Array.from({ length: SNOW_N * 3 }, (_, i) => i % 3 === 1 ? rnd(0, PY) : rnd(-1, 1) * (i % 3 ? PZ : PX));
  const wtmp = new THREE.Object3D(), slant = new THREE.Euler(0, 0, .12);
  let wx = wxOf(null), flash = 0, nextFlash = 4, wxT = 0;
  function wxPlace() {
    const nr = wx.rodzaj === "ulewa" || wx.rodzaj === "burza" ? RAIN_N : wx.rodzaj === "deszcz" ? 560 : wx.rodzaj === "deszcz_snieg" ? 320 : 0;
    const ns = wx.rodzaj === "snieg" ? SNOW_N : wx.rodzaj === "deszcz_snieg" ? 220 : 0;
    for (let i = 0; i < nr; i++) { wtmp.position.set(rainP[i * 3], rainP[i * 3 + 1], rainP[i * 3 + 2]); wtmp.rotation.copy(slant); wtmp.scale.setScalar(1);
      wtmp.updateMatrix(); rain.setMatrixAt(i, wtmp.matrix); }
    for (let i = 0; i < ns; i++) { wtmp.position.set(snowP[i * 3] + Math.sin(wxT * .9 + i) * .25, snowP[i * 3 + 1], snowP[i * 3 + 2]); wtmp.rotation.set(0, 0, 0);
      wtmp.scale.setScalar(.7 + (i % 5) * .12); wtmp.updateMatrix(); snow.setMatrixAt(i, wtmp.matrix); }
    rain.count = nr; snow.count = ns; rain.instanceMatrix.needsUpdate = snow.instanceMatrix.needsUpdate = true;
  }
  const wxAnim = () => !REDUCED && (wx.rodzaj !== "jasno" && wx.rodzaj !== "mgla");
  function wxTick(dt) {
    wxT += dt;
    clouds.forEach((g, i) => { if (!g.visible || REDUCED) return; g.position.x += dt * g.userData.v * (1 + 2.5 * wx.wiatr);
      if (g.position.x > CL_X) g.position.x -= 2 * CL_X; });
    if (!REDUCED && (rain.count || snow.count)) {
      const vr = 17 * dt, vs = 1.3 * dt;
      for (let i = 0; i < rain.count; i++) { rainP[i * 3 + 1] -= vr; rainP[i * 3] -= vr * .12; if (rainP[i * 3 + 1] < 0) { rainP[i * 3 + 1] += PY; rainP[i * 3] = rnd(-PX, PX); } }
      for (let i = 0; i < snow.count; i++) { snowP[i * 3 + 1] -= vs * (.8 + (i % 4) * .15); if (snowP[i * 3 + 1] < 0) snowP[i * 3 + 1] += PY; }
      wxPlace();
    }
    if (wx.rodzaj === "burza" && !REDUCED) {                       // błysk co kilka sekund: krótko rozjaśnia niebo i scenę
      nextFlash -= dt; if (nextFlash < 0) { flash = 1; nextFlash = rnd(4, 9); }
      if (flash > 0) { flash = Math.max(0, flash - dt * 4); hemi.intensity = wxHemi + flash * 2.6; }
    }
  }
  let wxHemi = 1;

  // ---- przepływy energii: krótkie, świecące kreski płynące po krzywej ----
  const houseP = (x, y, z) => P(house.position.x + x, y, house.position.z + z);
  const roofPt = houseP(.4, HH + RISE * .45, half * .55), homePt = houseP(DX, 2.4, half + .3);
  const inWall = houseP(-HW / 2 - .15, 3.6, half - .4), frontL = houseP(-HW / 2 + .4, 3.4, half + .2), frontR = houseP(HW / 2 - .4, 1.2, half + .3);
  batt.updateMatrixWorld(true);
  const invPt = batt.localToWorld(P(-.25, 2.2, .3)), battIn = batt.localToWorld(P(.35, .9, .35));
  const sideHi = houseP(-HW / 2 - .12, HH - .3, -.6), battFront = houseP(-HW / 2 - .6, .35, half + .9), battFront2 = houseP(-HW / 2 + .6, .35, half + 1.2);
  const gutterL = houseP(-HW / 2 + .1, HH + .02, half + .5), gutterR = houseP(HW / 2 - .1, HH + .02, half + .5);

  const wireIn = [POLE_TOP, sag, EAVE];
  const C = (...pts) => new THREE.CatmullRomCurve3(pts, false, "catmullrom", .2);
  const PATHS = {
    "grid>home": C(...wireIn, inWall, frontL, homePt),
    "grid>batt": C(...wireIn, sideHi, invPt, battIn),
    "sun>home": C(roofPt, houseP(-.2, HH + .15, half + .6), houseP(-.1, HH - .4, half + .2), homePt),
    "sun>batt": C(roofPt, houseP(-2.8, HH + .9, 2.6), gutterL, sideHi, invPt, battIn),
    "sun>grid": C(roofPt, houseP(-2.8, HH + .9, 2.6), gutterL, ...[...wireIn].reverse()),
    "batt>home": C(battIn, houseP(-HW / 2 - .7, .35, .6), battFront, battFront2, houseP(DX - 1.4, .35, half + 1.3), homePt),
    "batt>grid": C(battIn, invPt, sideHi, ...[...wireIn].reverse()),
  };
  // Czytelność (18 gru): grube, świecące „rury” z ciemnym obrysem (widać je też w dzień na jasnym tle)
  // i wyraźne kreski płynące w kierunku przepływu.
  // przepływ = cienki przewód + świecące „komety” sunące w kierunku prądu (jasna głowa, gasnący ogon)
  const SEG = 30, MAXP = SEG * 3, flows = {}, dashG = new THREE.SphereGeometry(.13, 12, 8);
  function makeFlow(c, color) {
    const m = new THREE.InstancedMesh(dashG, new THREE.MeshBasicMaterial({ color: new THREE.Color(color).lerp(new THREE.Color(0xffffff), .3).multiplyScalar(1.6), toneMapped: false, transparent: true, blending: THREE.AdditiveBlending, depthWrite: false }), MAXP);
    m.frustumCulled = false; m.count = 0; m.renderOrder = 3; scene.add(m);
    const back = new THREE.Mesh(new THREE.TubeGeometry(c, 140, .07, 8), new THREE.MeshBasicMaterial({ color: 0x0a1020, transparent: true, opacity: 0, depthWrite: false }));
    back.renderOrder = 1; scene.add(back);
    const tube = new THREE.Mesh(new THREE.TubeGeometry(c, 140, .032, 6), new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0, toneMapped: false, depthWrite: false }));
    tube.renderOrder = 2; scene.add(tube);
    tube.userData.back = back;
    return { curve: c, mesh: m, tube, back, w: 0, phase: Math.random(), len: c.getLength() };
  }
  const flowOn = (f) => { f.tube.material.opacity = f.w ? .75 : 0; f.back.material.opacity = f.w ? .25 : 0; };
  Object.entries(PATHS).forEach(([k, c]) => { flows[k] = makeFlow(c, /grid$/.test(k) ? COL.export : COL[k.split(">")[0]]); });

  // ---- urządzenia (Eddi / bojler, samochód, gniazdka…) przy domu – każde z własnym przewodem od domu ----
  const DEV_COL = { ciepla_woda: 0xff8a5c, ev: 0x7c9bff, pompa_ciepla: 0xff6b7a, ogrzewanie: 0xff9f43, gniazdko: 0xb7c2d3 };
  // miejsca na urządzenia; samochód zawsze na podjeździe przed garażem, przy wallboxie
  const SLOTS = [P(-9.8, 0, 4.6), P(9.9, 0, 5.4), P(-9.6, 0, -5.4), P(9.9, 0, 7.3)], EV_SLOT = P(7.0, 0, 4.9),
    HP_SLOT = P(gar.position.x - GW / 2 - .4, 0, gar.position.z + .75);   // pompa ciepła: na bocznej ścianie garażu, plecami do ściany (jak baterie na ścianie domu), obok drzwi
  const devs = new Map();                                       // id → {group, flow}
  function buildDevice(kat) {
    const g = new THREE.Group();
    if (kat === "ev") {                                  // samochód elektryczny (hatchback): lakier z połyskiem, przeszklona kabina, światła, gniazdo ładowania
      const paint = new THREE.MeshPhysicalMaterial({ color: 0x2f4f96, roughness: .32, metalness: .45, clearcoat: 1, clearcoatRoughness: .12, envMapIntensity: .6 });
      const glass = new THREE.MeshPhysicalMaterial({ color: 0x0b111d, roughness: .08, metalness: .3, clearcoat: 1, envMapIntensity: .8 });
      const dark = mat(0x121419, { roughness: .7 });
      const side = (pts) => { const sh = new THREE.Shape(); sh.moveTo(...pts[0]); pts.slice(1).forEach((q) => q.length === 4 ? sh.quadraticCurveTo(...q) : sh.lineTo(...q)); return sh; };
      const ext = (sh, d, bev) => { const geo = new THREE.ExtrudeGeometry(sh, { depth: d, bevelEnabled: true, bevelSize: bev, bevelThickness: bev, bevelSegments: 4, curveSegments: 10 }); geo.translate(0, 0, -d / 2); return geo; };
      // dolna bryła: niska maska, krótki tył, nadkola
      const body = side([[-1.95, .32], [1.9, .32], [2.06, .36, 2.04, .6], [2.0, .82], [1.85, .92, 1.5, .95], [-1.7, .98], [-1.98, .96, -2.0, .72], [-2.02, .4], [-2.0, .32, -1.95, .32]]);
      [[1.3], [-1.3]].forEach(([x]) => { const h = new THREE.Path(); h.absarc(x, .3, .46, 0, Math.PI, false); body.holes.push(h); });
      g.add(new THREE.Mesh(ext(body, 1.62, .1), paint));
      // kabina ze szkła (węższa od nadwozia) przykryta dachem w kolorze lakieru
      const cab = side([[1.08, .9], [.2, 1.46], [-1.25, 1.48], [-1.62, 1.3, -1.78, .92]]);
      g.add(new THREE.Mesh(ext(cab, 1.36, .07), glass));
      const roof = side([[.24, 1.44], [.05, 1.56], [-1.2, 1.57], [-1.36, 1.56, -1.42, 1.44]]);
      g.add(new THREE.Mesh(ext(roof, 1.38, .06), paint));
      // koła: opona, felga, ciemne wnętrze nadkola
      [[-1.3, .8], [1.3, .8], [-1.3, -.8], [1.3, -.8]].forEach(([x, z]) => {
        const t = new THREE.Mesh(new THREE.CylinderGeometry(.37, .37, .26, 24), mat(0x15171c, { roughness: .85 })); t.rotation.x = Math.PI / 2; t.position.set(x, .37, z); g.add(t);
        const r = new THREE.Mesh(new THREE.CylinderGeometry(.24, .24, .27, 20), mat(0xb8bec8, { metalness: .9, roughness: .3 })); r.rotation.x = Math.PI / 2; r.position.set(x, .37, z); g.add(r);
        const hub = new THREE.Mesh(new THREE.CylinderGeometry(.07, .07, .28, 10), dark); hub.rotation.x = Math.PI / 2; hub.position.set(x, .37, z); g.add(hub); });
      // światła: biały pas z przodu, czerwony z tyłu; czarny pas progowy
      const hl = new THREE.Mesh(new THREE.BoxGeometry(.06, .08, 1.5), new THREE.MeshBasicMaterial({ color: 0xfff3d6, toneMapped: false })); hl.position.set(2.15, .74, 0); g.add(hl);
      const tl = new THREE.Mesh(new THREE.BoxGeometry(.06, .08, 1.6), new THREE.MeshBasicMaterial({ color: 0xff3b4a, toneMapped: false })); tl.position.set(-2.11, .8, 0); g.add(tl);
      [.83, -.83].forEach((z) => { const sill = new THREE.Mesh(new THREE.BoxGeometry(1.7, .1, .04), dark); sill.position.set(0, .36, z); g.add(sill); });
      // gniazdo ładowania na prawym tylnym błotniku – świeci razem z wallboxem
      const port = new THREE.Mesh(new THREE.CylinderGeometry(.1, .1, .04, 20), dark); port.rotation.x = Math.PI / 2; port.position.set(-1.55, .8, -.93); g.add(port);
      const ring = new THREE.Mesh(new THREE.TorusGeometry(.1, .016, 8, 24), wbLedM); ring.position.set(-1.55, .8, -.95); g.add(ring);
      g.userData.glow = wbLedM; g.userData.wallbox = true; g.userData.top = P(0, 1.7, 0); g.userData.port = P(-1.55, .8, -.97);
    } else if (kat === "pompa_ciepla") {                 // jednostka zewnętrzna: obudowa, wentylator za kratką, stopki, rurki do ściany domu
      const W = 1.6, H = 1.3, D = .56, Y = .2, white = mat(0xf1f3f5, { roughness: .4 }), dark = mat(0x23272f, { roughness: .7 }), grey = mat(0x9aa2ad, { roughness: .5 });
      add(new THREE.BoxGeometry(W + .3, .08, D + .3), stoneM, 0, .04, 0, g);                                  // betonowa płyta
      [-.55, .55].forEach((x) => add(new THREE.BoxGeometry(.12, .14, D + .04), dark, x, .14, 0, g));          // stopki
      const body = add(new THREE.ExtrudeGeometry(rounded(W, H, .07), { depth: D - .06, bevelEnabled: true, bevelSize: .02, bevelThickness: .03, bevelSegments: 2, curveSegments: 6 }), white, 0, 0, 0, g);
      body.geometry.computeBoundingBox(); const bb = body.geometry.boundingBox;
      body.position.set(-(bb.min.x + bb.max.x) / 2, Y - bb.min.y, -(bb.min.z + bb.max.z) / 2);
      const F = D / 2, fx = -.24, fy = Y + H / 2 + .02, R0 = .5;
      add(new THREE.CylinderGeometry(R0, R0, .02, 40), dark, fx, fy, F + .005, g, [Math.PI / 2, 0, 0]);       // otwór wentylatora
      const fan = new THREE.Group(); fan.position.set(fx, fy, F + .035); g.add(fan);
      const blade = new THREE.Shape(); blade.moveTo(.05, -.05); blade.quadraticCurveTo(.26, -.2, .44, -.1); blade.quadraticCurveTo(.47, .06, .4, .17); blade.quadraticCurveTo(.22, .08, .05, .05);
      const bladeM = mat(0x9fa8b5, { roughness: .45, side: THREE.DoubleSide });
      for (let i = 0; i < 3; i++) { const b = new THREE.Mesh(new THREE.ShapeGeometry(blade, 8), bladeM); b.rotation.z = i * Math.PI * 2 / 3; fan.add(b); }
      add(new THREE.CylinderGeometry(.09, .09, .04, 20), grey, 0, 0, .005, fan, [Math.PI / 2, 0, 0]);
      [.2, .35].forEach((r) => add(new THREE.TorusGeometry(r, .009, 6, 40), white, fx, fy, F + .075, g));     // kratka
      add(new THREE.TorusGeometry(R0, .03, 8, 48), white, fx, fy, F + .05, g);
      for (let i = 0; i < 4; i++) add(new THREE.BoxGeometry(R0 * 2, .014, .014), white, fx, fy, F + .075, g, [0, 0, i * Math.PI / 4]);
      for (let i = 0; i < 6; i++) add(new THREE.BoxGeometry(.3, .02, .012), grey, .57, Y + .28 + i * .09, F + .006, g);   // żaluzja serwisowa
      const led = add(new THREE.BoxGeometry(.26, .06, .02), new THREE.MeshBasicMaterial({ color: DEV_COL[kat], toneMapped: false }), .57, Y + H - .2, F + .01, g);
      [.0, .14].forEach((o) => add(new THREE.CylinderGeometry(.035, .035, .3, 10), o ? grey : dark, W / 2 - .15 - o, Y + H - .25, -D / 2 - .05, g, [Math.PI / 2, 0, 0]));   // rurki w ścianę
      g.userData.glow = led.material; g.userData.fan = fan; g.userData.top = P(.1, Y + H + .02, 0);
    } else {                                                     // inne urządzenie: mała skrzynka z lampką
      const box = new THREE.Mesh(new THREE.BoxGeometry(1.2, 1.2, 1.2), mat(0xeef1f5, { roughness: .5 })); box.position.y = .6; g.add(box);
      const led = new THREE.Mesh(new THREE.BoxGeometry(.5, .12, .02), new THREE.MeshBasicMaterial({ color: DEV_COL[kat] || 0xb7c2d3, toneMapped: false })); led.position.set(0, .9, .61); g.add(led);
      g.userData.glow = led.material; g.userData.top = P(0, 1.3, 0);
    }
    g.traverse((o) => { if (o.isMesh) o.castShadow = o.receiveShadow = true; });
    return g;
  }
  function setDevices(list) {
    // grzanie wody (Eddi) nie jest rysowane – jego stan, moc i temperatura wody są na karcie obok makiety
    const want = (list || []).filter((d) => d.kategoria !== "ciepla_woda").slice(0, SLOTS.length), key = want.map((d) => d.id + ":" + d.kategoria).join(",");
    if (key !== setDevices.key) {
      setDevices.key = key;
      devs.forEach((d) => { scene.remove(d.group, d.flow.mesh, d.flow.tube, d.flow.back);
        [d.group, d.flow.mesh, d.flow.tube, d.flow.back].forEach((o) => o.traverse((x) => { x.geometry?.dispose?.(); x.material?.dispose?.(); })); });
      devs.clear();
      want.forEach((d, i) => {
        const g = buildDevice(d.kategoria), hp1 = d.kategoria === "pompa_ciepla" && want.findIndex((x) => x.kategoria === "pompa_ciepla") === i,
          at = d.kategoria === "ev" ? EV_SLOT : hp1 ? HP_SLOT : SLOTS[i]; g.position.copy(at);
        if (d.kategoria === "ev") g.rotation.y = -Math.PI / 2;              // auto przodem do ulicy
        else if (at.x > 0) g.rotation.y = -Math.PI / 2;
        scene.add(g); g.updateMatrixWorld(true);
        const top = g.userData.wallbox ? WALLBOX.clone() : g.localToWorld(g.userData.top.clone()), from = houseP(at.x < 0 ? -HW / 2 : HW / 2, 1.2, Math.min(half - .3, at.z - house.position.z));
        const mid = P((from.x + top.x) / 2, Math.max(from.y, top.y) + 1.2, (from.z + top.z) / 2);
        let pts = [homePt, from, mid, top];
        if (g.userData.wallbox) {
          // zasilanie z domu: przy ziemi wzdłuż frontu do garażu, rurką w górę do wallboxa, dalej kablem leżącym na podjeździe do gniazda auta
          const port = g.localToWorld(g.userData.port.clone()), out = port.clone().add(P(.22, 0, 0));
          // kabel: z dołu wallboxa łagodnie na ziemię, po podjeździe i lekkim łukiem do wtyczki w gnieździe auta
          const cable = new THREE.CatmullRomCurve3([WB_LOW, P(WB_LOW.x - .02, .5, WB_LOW.z + .12), P(WB_LOW.x - .2, .04, WB_LOW.z + .65),
            P((WB_LOW.x + out.x) / 2 + .1, .04, (WB_LOW.z + out.z) / 2 + .2), P(out.x + .35, .05, out.z), P(out.x + .1, .45, out.z), out], false, "centripetal");
          const cm = new THREE.Mesh(new THREE.TubeGeometry(cable, 80, .03, 8), mat(0x1a1d24, { roughness: .55 }));
          cm.castShadow = true; g.attach(cm);
          const plug = new THREE.Mesh(new THREE.CylinderGeometry(.06, .075, .24, 12), mat(0x1a1d24, { roughness: .4 }));
          plug.rotation.z = Math.PI / 2; plug.position.copy(port).add(P(.12, 0, 0)); g.attach(plug);
          pts = [homePt, homePt.clone().setY(.4).add(P(.6, 0, .6)), houseP(HW / 2 - .4, .3, half + 1.0), P(gar.position.x - GW / 2 - .1, .25, WB_IN.z + .5),
            P(WB_IN.x - .6, .1, WB_IN.z + .3), WB_IN, P(WB_IN.x, .9, WB_IN.z), WALLBOX, ...cable.points.slice(1)];
        }
        // pompa: przewód po gzymsie wzdłuż frontu, za narożnik i w dół do obudowy
        if (hp1) pts = [homePt, houseP(1.5, 2.9, half + .22), houseP(HW / 2 - .3, 2.9, half + .22), houseP(HW / 2 + .3, 2.75, half + .05), P(top.x - .1, 2.5, top.z + .1), top];
        const fl = makeFlow(C(...pts), DEV_COL[d.kategoria] || 0xb7c2d3);
        devs.set(d.id, { group: g, flow: fl });
      });
    }
    want.forEach((d) => { const x = devs.get(d.id); if (!x) return; x.flow.w = (d.w || 0) > 15 ? d.w : 0;
      flowOn(x.flow); x.group.userData.glow.opacity = 1;
      x.group.userData.glow.color.set(DEV_COL[d.kategoria] || 0xb7c2d3).multiplyScalar(x.flow.w ? 1.4 : .35); });
  }

  let st = { pv: 0, dom: 0, bateria: 0, soc: 50, time: new Date(), rise: null, set: null, edges: [], devices: [] };
  const tmp = new THREE.Object3D(), up = P(0, 1, 0), tng = new THREE.Vector3(), side = new THREE.Vector3(), view = new THREE.Vector3(), spin = new THREE.Quaternion();

  function apply() {
    const rise = st.rise || new Date(new Date(st.time).setHours(8, 30, 0, 0)), set = st.set || new Date(new Date(st.time).setHours(16, 0, 0, 0));
    const d = dayPhase(st.time, rise, set);
    // słońce po łuku nad makietą (wschód z lewej, zachód z prawej); w nocy księżyc wysoko z tyłu
    const ang = Math.PI * clamp(d.up ? d.p : .5, 0, 1);
    const orbPos = d.up ? P(-Math.cos(ang) * 12.5, 2.5 + Math.sin(ang) * 4.5, -8) : P(5, 9.5, -11);
    orb.position.copy(orbPos); halo.position.copy(orbPos);
    orbM.color.set(d.up ? (d.dusk > .5 ? 0xffa25a : 0xffd27a) : 0xe6ecff);
    haloM.color.set(d.up ? 0xffc86a : 0x9fb3ff); haloM.opacity = d.up ? .55 : .35; halo.scale.setScalar(d.up ? 5.5 : 4);
    key.position.copy(orbPos).setY(Math.max(orbPos.y, 9)).multiplyScalar(2); key.target.position.set(0, 0, 0);
    key.color.set(d.up ? (d.dusk > .4 ? 0xffc08a : 0xfff4e2) : 0xaabdff);
    key.intensity = d.up ? lerp(1.2, 1.9, d.high) : .45;
    hemi.intensity = d.up ? .8 : .35; scene.environmentIntensity = d.up ? .3 : .07; hemi.color.set(d.up ? 0xe4ecff : 0x8ea2d6); hemi.groundColor.set(d.up ? 0x404858 : 0x1c2234);
    tileTopM.color.set(d.up ? 0xffffff : 0x6c7077);
    lampM.color.set(d.up ? 0x6d6656 : 0xffd9a0).multiplyScalar(d.up ? 1 : 2.2);
    spill.forEach((l) => { l.intensity = d.up ? 0 : 9; });
    // tło okna sceny: dzień / zmierzch / noc (spokojny gradient za makietą)
    paintBg(d.up ? (d.dusk > .35 ? ["#e9c7ad", "#8d8a96", "#3b3c44"] : ["#e9edf2", "#c3c9d1", "#8e959f"]) : ["#2b2d31", "#1c1d20", "#131416"]);
    host.style.setProperty("--h3-bg", d.up
      ? (d.dusk > .35 ? "radial-gradient(120% 90% at 50% 0%,#e9c7ad 0%,#8d8a96 45%,#3b3c44 100%)" : "radial-gradient(120% 90% at 50% 0%,#e9edf2 0%,#c3c9d1 45%,#8e959f 100%)")
      : "radial-gradient(120% 90% at 50% 0%,#2b2d31 0%,#1c1d20 55%,#131416 100%)");
    host.dataset.day = d.up ? "1" : "0";
    // pogoda: zachmurzenie przyciemnia słońce i cienie, szare niebo, mokra płyta przy deszczu, mgła
    wx = wxOf(st.pogoda); const c = wx.c, wet = /deszcz|ulewa|burza/.test(wx.rodzaj), dark = wet || wx.rodzaj === "snieg";
    const shown = c > .12 ? Math.min(clouds.length, Math.round(1 + c * 6)) : 0;
    clouds.forEach((g, i) => { g.visible = i < shown; });
    cloudM.color.set(d.up ? (dark ? 0x9aa1ab : c > .7 ? 0xd3d8de : 0xffffff) : (dark ? 0x3a3f48 : 0x5a6170));
    cloudM.opacity = dark ? 1 : .92;
    const hide = c > .72;                                            // gęste chmury zasłaniają słońce / księżyc
    orb.visible = !hide; haloM.opacity *= 1 - c * .7;
    key.intensity *= 1 - .62 * c; key.shadow.radius = 4 + 10 * c;
    if (d.up) { hemi.intensity *= 1 + .25 * c; scene.environmentIntensity *= 1 - .3 * c; }
    wxHemi = hemi.intensity;
    tileTopM.roughness = wet ? .42 : .9; if (wet) tileTopM.color.multiplyScalar(.82);
    grassM.color.set(wx.rodzaj === "snieg" ? 0xdfe5ea : wet ? 0xb8c4b0 : 0xffffff); grassM.roughness = wet ? .55 : .95;
    mulchM.color.set(wx.rodzaj === "snieg" ? 0xd9dfe4 : wet ? 0xa8a8a8 : 0xffffff); gravelM.color.set(wx.rodzaj === "snieg" ? 0xe6eaee : wet ? 0xb9b2a6 : 0xffffff);
    if (!d.up) { mulchM.color.multiplyScalar(.55); gravelM.color.multiplyScalar(.55); }   // śnieg bieli trawnik, deszcz go przyciemnia
    if (!d.up) grassM.color.multiplyScalar(.55);
    rainM.opacity = d.up ? .5 : .35; snowM.color.set(d.up ? 0xffffff : 0xc9d3e6);
    scene.fog = wx.rodzaj === "mgla" ? new THREE.Fog(d.up ? 0xd6dade : 0x24262b, 34, 72) : null;
    if (c > .55 || wx.rodzaj !== "jasno") {
      const g = d.up ? (dark ? ["#b7bcc3", "#8f959d", "#5e646c"] : ["#d9dde2", "#b1b7bf", "#7d848d"]) : ["#24262a", "#18191c", "#101113"];
      paintBg(g);
      host.style.setProperty("--h3-bg", `radial-gradient(120% 90% at 50% 0%,${g[0]} 0%,${g[1]} 50%,${g[2]} 100%)`);
    }
    wxPlace();
    // dom: panele, okna, bateria
    const pv = Math.max(0, st.pv || 0), dom = Math.max(0, st.dom || 0);
    panelM.emissiveIntensity = pv > 40 ? .12 + Math.min(.75, pv / 4000) : 0;
    winM.emissiveIntensity = d.up ? Math.min(.25, dom / 8000) : 1.4 + Math.min(1.8, dom / 900);
    const soc = clamp(st.soc ?? 0, 0, 100) / 100, h = Math.max(.03, 1.8 * soc);
    lvl.scale.y = h; lvl.position.y = .3 + h / 2;
    Object.values(flows).forEach((f) => { f.w = 0; });
    (st.edges || []).forEach(([a, b, w]) => { const f = flows[a + ">" + b]; if (f && w > 15) f.w = w; });
    Object.values(flows).forEach(flowOn);
    setDevices(st.devices);
  }

  const composer = new EffectComposer(renderer);
  composer.addPass(new RenderPass(scene, camera));
  const bloom = new UnrealBloomPass(new THREE.Vector2(512, 512), .38, .4, .98);   // świecą tylko jasne rzeczy: przepływy, okna, panele, słońce
  composer.addPass(bloom);
  // tilt-shift: ostry pas na wysokości domu, góra i dół kadru lekko rozmyte – scena wygląda jak sfotografowana miniatura
  const tiltShader = (dir) => ({ uniforms: { tDiffuse: { value: null }, res: { value: new THREE.Vector2(1, 1) }, focus: { value: .5 }, band: { value: .27 }, amt: { value: 2.4 }, dir: { value: dir } },
    vertexShader: "varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position,1.); }",
    fragmentShader: `uniform sampler2D tDiffuse; uniform vec2 res; uniform float focus, band, amt; uniform vec2 dir; varying vec2 vUv;
      void main(){ float d = max(0., abs(vUv.y - focus) - band); float r = clamp(d * 4.0, 0., 1.) * amt;
        vec4 c = vec4(0.); float w = 0.;
        for (int i = -4; i <= 4; i++) { float k = float(i); float wt = exp(-k*k/8.); c += texture2D(tDiffuse, vUv + dir * k * r / res) * wt; w += wt; }
        gl_FragColor = c / w; }` });
  const tiltH = new ShaderPass(tiltShader(new THREE.Vector2(1, 0))), tiltV = new ShaderPass(tiltShader(new THREE.Vector2(0, 1)));
  // tilt-shift wyłączony – rozmywał krawędzie kadru i zmniejszał czytelność
  composer.addPass(new OutputPass());
  // makieta stoi w miejscu – obraca się tylko, gdy użytkownik ją przeciągnie (bez samoczynnego ruchu)
  controls.autoRotate = false;
  let raf = 0, last = performance.now(), visible = true, alive = true, frames = 0;
  function frame(t) {
    raf = -2; if (!alive) { raf = 0; return; }       // -2: klatka w toku (kick() w tym czasie nic nie dubluje)
    try {
      const dt = Math.min(.05, (t - last) / 1000); last = t;
      controls.update();
      [...Object.values(flows), ...[...devs.values()].map((d) => d.flow)].forEach((f) => {
        if (!f.w) { f.mesh.count = 0; return; }
        // 1–3 komety zależnie od mocy; ogon ~2 j. długości, zanika ku tyłowi; na końcach przewodu komety wygasają
        const K = f.w > 1500 ? 3 : f.w > 400 ? 2 : 1, speed = (1.6 + 2.4 * Math.log10(1 + f.w / 80)) / f.len, du = 3.2 / f.len / SEG;
        if (!REDUCED) f.phase = (f.phase + dt * speed) % 1;
        let n = 0;
        for (let k = 0; k < K; k++) { const head = (f.phase + k / K) % 1;
          for (let j = 0; j < SEG; j++) { const u = head - j * du; if (u < 0) break;
            const fade = Math.pow(1 - j / SEG, 1.6) * Math.min(1, Math.sin(Math.PI * head) * 5);
            tmp.position.copy(f.curve.getPointAt(u)); tmp.quaternion.identity(); tmp.scale.setScalar((j ? 1 : 1.35) * fade);
            tmp.updateMatrix(); f.mesh.setMatrixAt(n++, tmp.matrix); } }
        f.mesh.count = n;
        f.mesh.instanceMatrix.needsUpdate = true;
      });
      // wentylator pompy: kręci się tylko, gdy pompa bierze prąd; szybciej przy większej mocy
      if (!REDUCED) devs.forEach((d) => { if (d.group.userData.fan && d.flow.w) d.group.userData.fan.rotation.z -= dt * (3 + Math.min(6, d.flow.w / 400)); });
      wxTick(dt);
      composer.render(dt); frames++;
      placeTags();
    } finally { raf = 0; }                            // błąd w jednej klatce nie może zatrzymać makiety na zawsze
    next();
  }
  // oszczędzanie (tablet na ścianie): pełna płynność tylko przy dotyku; gdy płynie prąd – 30 kl./s;
  // gdy nic nie płynie i nikt nie dotyka – obraz stoi i odświeża się dopiero po zmianie danych / rozmiaru / dotyku.
  let touchAt = 0, idleT = 0;
  controls.addEventListener("start", () => { touchAt = Infinity; kick(); });
  controls.addEventListener("end", () => { touchAt = performance.now(); kick(); });
  controls.addEventListener("change", () => kick());
  function next() {
    if (!visible || !alive) return;
    const busy = touchAt === Infinity || performance.now() - touchAt < 1500;
    const moving = wxAnim() || (!REDUCED && [...Object.values(flows), ...[...devs.values()].map((d) => d.flow)].some((f) => f.w));   // opady też się ruszają
    if (busy) raf = requestAnimationFrame(frame);
    else if (moving) raf = requestAnimationFrame(function wait(t) {         // ~30 kl./s: co druga klatka ekranu bez rysowania
      if (t - last < 30) { raf = requestAnimationFrame(wait); return; } frame(t); });
  }
  // ---- małe etykiety z mocą przy aktywnych elementach (słońce, sieć, bateria, dom, urządzenia) ----
  const tagBox = document.createElement("div"); tagBox.className = "h3tags"; host.appendChild(tagBox);
  const tagEls = {};
  const ANCH = { sun: houseP(.4, HH + RISE + 1.6, .2), grid: P(POLE_TOP.x + .4, 5.2, POLE_TOP.z + 1.4),
    batt: invPt.clone().add(P(-.3, 1.4, 0)), home: houseP(DX, .3, half + 3.4) };
  const pv3 = new THREE.Vector3();
  function placeTags() {
    const w = host.clientWidth, h = host.clientHeight, tags = st.tags || {}, boxes = [];
    Object.keys(tagEls).forEach((k) => { if (!tags[k]) { tagEls[k].remove(); delete tagEls[k]; } });
    Object.entries(tags).forEach(([k, v]) => {
      let a = ANCH[k];
      if (!a && k.startsWith("d_")) { const d = devs.get(k.slice(2)); if (d) a = d.group.localToWorld(d.group.userData.top.clone()).add(P(0, 1.1, 0)); }
      if (!a) return;
      let el = tagEls[k];
      if (!el) { el = tagEls[k] = document.createElement("div"); el.className = "h3tag"; tagBox.appendChild(el); }
      if (el.dataset.t !== v.t || el.dataset.c !== v.c) { el.dataset.t = v.t; el.dataset.c = v.c; el.style.setProperty("--c", v.c);
        if (v.h) el.innerHTML = v.h;                                // gotowy HTML (ikona + wartość + opis) – teksty już escapowane w index.html
        else { el.innerHTML = "<i></i>"; el.appendChild(document.createTextNode(v.t)); } el.title = v.t; }
      pv3.copy(a).project(camera);
      boxes.push({ el, x: (pv3.x * .5 + .5) * w, y: (-pv3.y * .5 + .5) * h, bw: el.offsetWidth || 70, bh: el.offsetHeight || 22 });
    });
    // etykiety nie nachodzą na siebie: kolejną zsuwamy w dół (albo w górę przy dolnej krawędzi), i trzymamy w kadrze
    boxes.sort((p, q) => p.y - q.y);
    boxes.forEach((b, i) => {
      for (let tries = 0; tries < 6; tries++) {
        const hit = boxes.slice(0, i).find((o) => Math.abs(o.x - b.x) < (o.bw + b.bw) / 2 + 4 && Math.abs(o.y - b.y) < (o.bh + b.bh) / 2 + 3);
        if (!hit) break;
        b.y = hit.y + (hit.bh + b.bh) / 2 + 4;
      }
      b.x = clamp(b.x, b.bw / 2 + 4, w - b.bw / 2 - 4); b.y = clamp(b.y, b.bh / 2 + 4, h - b.bh / 2 - 4);
      b.el.style.transform = `translate(${b.x.toFixed(0)}px,${b.y.toFixed(0)}px) translate(-50%,-50%)`;
    });
  }
  const kick = () => { if (!raf && visible && alive) { last = performance.now(); raf = requestAnimationFrame(frame); } };
  kick.stop = () => { clearTimeout(idleT); if (raf > 0) cancelAnimationFrame(raf); raf = 0; };
  function resize() {
    const w = host.clientWidth || 600, h = host.clientHeight || 360, a = w / h;
    const H = Math.max(7.2, 12.6 / a);   // pół wysokości kadru: cała działka mieści się w szerokości (telefon i tablet)
    Object.assign(camera, { left: -H * a, right: H * a, top: H, bottom: -H }); camera.updateProjectionMatrix();
    renderer.setSize(w, h, false); composer.setSize(w, h); bloom.resolution.set(w / 2, h / 2);
    [tiltH, tiltV].forEach((p) => p.uniforms.res.value.set(w, h)); kick();
  }
  const ro = new ResizeObserver(resize); ro.observe(host); resize();
  const io = new IntersectionObserver(([e]) => { visible = e.isIntersecting && !document.hidden; visible ? kick() : kick.stop(); }); io.observe(host);
  const onVis = () => { visible = !document.hidden; visible ? kick() : kick.stop(); };
  document.addEventListener("visibilitychange", onVis);
  const onCtxLost = () => { kick.stop(); if (alive) onLost?.(); };
  canvas.addEventListener("webglcontextlost", onCtxLost);

  return {
    set(next) { st = { ...st, ...next }; apply(); kick(); },
    get lost() { return renderer.getContext().isContextLost(); },
    get frames() { return frames; },                              // licznik klatek (testy oszczędzania)
    destroy() {
      alive = false; kick.stop(); ro.disconnect(); io.disconnect(); document.removeEventListener("visibilitychange", onVis);
      controls.dispose(); composer.dispose?.(); pmrem.dispose(); renderer.dispose();
      scene.traverse((o) => { o.geometry?.dispose?.(); const m = o.material; (Array.isArray(m) ? m : [m]).forEach((x) => { x?.map?.dispose?.(); x?.dispose?.(); }); });
      canvas.removeEventListener("webglcontextlost", onCtxLost);
      renderer.forceContextLoss();                                 // oddaj grafikę od razu – przeglądarka ma limit scen i zabiera najstarsze
      canvas.remove();
    },
    placeLabels() { placeTags(); },
  };
}

// miękka poświata wokół słońca/księżyca (tekstura z gradientu)
function haloTex() {
  const c = document.createElement("canvas"); c.width = c.height = 128;
  const g = c.getContext("2d"), r = g.createRadialGradient(64, 64, 0, 64, 64, 64);
  r.addColorStop(0, "rgba(255,255,255,.9)"); r.addColorStop(.25, "rgba(255,255,255,.35)"); r.addColorStop(1, "rgba(255,255,255,0)");
  g.fillStyle = r; g.fillRect(0, 0, 128, 128);
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; return t;
}
