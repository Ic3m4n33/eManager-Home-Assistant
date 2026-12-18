// =====================================================================================================
// eManager – makieta 3D domu (0.34.0)
//
// Dom jako mała, matowa makieta na kafelku (rzut izometryczny, Three.js / WebGL). Kolory są stonowane –
// jedyne mocne kolory w scenie to energia: panele żarzą się, gdy produkują, okna świecą przy zużyciu,
// bateria pokazuje poziom, a przewodami płynie światło w prawdziwym kierunku (szybciej przy większej mocy).
// Słońce i księżyc wędrują po łuku nad makietą według pory dnia. Obracanie palcem / myszą (w granicach).
//
// Moduł nie zna logiki aplikacji: dostaje stan (moce, %, czas) i rysuje. Liczby pokazuje strona pod sceną.
// Gdy WebGL nie działa – mount() rzuca wyjątek, a aplikacja zostaje przy schemacie 2D.
// =====================================================================================================
import * as THREE from "three";
import { OrbitControls } from "./vendor/controls/OrbitControls.js";

const COL = { sun: 0xffb938, batt: 0x3ee6a8, grid: 0xff6b7a, export: 0x4fd1e8, home: 0x7cc4ff };
const REDUCED = matchMedia("(prefers-reduced-motion: reduce)").matches;
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const lerp = (a, b, t) => a + (b - a) * t;
const P = (x, y, z) => new THREE.Vector3(x, y, z);
const mat = (color, o = {}) => new THREE.MeshStandardMaterial({ color, roughness: .92, metalness: 0, ...o });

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

export function mount(host) {
  const canvas = document.createElement("canvas");
  canvas.className = "h3d-canvas";
  host.prepend(canvas);
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
  if (!renderer.getContext()) throw new Error("WebGL niedostępny");
  renderer.setPixelRatio(Math.min(devicePixelRatio || 1, 2));
  renderer.setClearColor(0x000000, 0);
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.15;

  const scene = new THREE.Scene();
  // rzut izometryczny (kamera ortograficzna) – makieta zawsze w całości, bez zniekształceń perspektywy
  const camera = new THREE.OrthographicCamera(-10, 10, 10, -10, .1, 300);
  const TARGET = P(0, 2.4, 0);
  camera.position.copy(TARGET).add(P(26, 22, 34));
  const controls = new OrbitControls(camera, canvas);
  controls.target.copy(TARGET);
  controls.enableDamping = true; controls.dampingFactor = .08;
  controls.enablePan = false; controls.enableZoom = false; controls.rotateSpeed = .5;
  controls.minPolarAngle = .75; controls.maxPolarAngle = 1.2;
  const az0 = Math.atan2(26, 34); controls.minAzimuthAngle = az0 - .95; controls.maxAzimuthAngle = az0 + .75;

  // światło: miękkie otoczenie + jedno kierunkowe (słońce / księżyc) z miękkim cieniem
  const hemi = new THREE.HemisphereLight(0xdfe8ff, 0x3a4250, 1.1); scene.add(hemi);
  const key = new THREE.DirectionalLight(0xffffff, 2);
  key.castShadow = true; key.shadow.mapSize.set(1024, 1024);
  Object.assign(key.shadow.camera, { left: -16, right: 16, top: 16, bottom: -16, near: 1, far: 90 });
  key.shadow.bias = -.0005; key.shadow.normalBias = .02; key.shadow.radius = 4;
  scene.add(key, key.target);

  // ---- kafelek (podstawa makiety) ----
  const TW = 24, TD = 17, TH = 1.4;
  const tileG = new THREE.ExtrudeGeometry(rounded(TW, TD, 1.6), { depth: TH, bevelEnabled: true, bevelSize: .25, bevelThickness: .25, bevelSegments: 3, curveSegments: 16 });
  tileG.rotateX(-Math.PI / 2); tileG.translate(0, -TH - .25, 0);
  const tileTopM = mat(0x6f9a7e), tileSideM = mat(0x2a3344, { roughness: .8 });
  const tile = new THREE.Mesh(tileG, [tileTopM, tileSideM]); tile.receiveShadow = true; scene.add(tile);

  // ---- dom ----
  const wallM = mat(0xeef1f5), roofM = mat(0x46546b, { roughness: .75 }), trimM = mat(0xffffff);
  const house = new THREE.Group(); house.position.set(1.2, 0, -.6); scene.add(house);
  const HW = 8.4, HD = 6, HH = 4.2;
  const body = new THREE.Mesh(new THREE.BoxGeometry(HW, HH, HD), wallM); body.position.y = HH / 2; body.castShadow = body.receiveShadow = true; house.add(body);
  // szczyt (trójkąt ściany pod dachem)
  const gs = new THREE.Shape(); gs.moveTo(-HD / 2, 0); gs.lineTo(0, 2.5); gs.lineTo(HD / 2, 0); gs.lineTo(-HD / 2, 0);
  const gable = new THREE.Mesh(new THREE.ExtrudeGeometry(gs, { depth: HW, bevelEnabled: false }), wallM);
  gable.rotation.y = Math.PI / 2; gable.position.set(-HW / 2, HH, 0); gable.castShadow = true; house.add(gable);
  // dach: dwie płyty z okapem
  const RISE = 2.5, half = HD / 2, slope = Math.atan2(RISE, half), RL = Math.hypot(RISE, half) + .7, RT = .32;
  const roofG = new THREE.BoxGeometry(HW + 1, RT, RL);
  [1, -1].forEach((sgn) => {
    const r = new THREE.Mesh(roofG, roofM);
    r.rotation.x = sgn * slope;
    const mid = RL / 2 - .35;                                    // środek płyty od kalenicy
    r.position.set(0, HH + RISE - Math.sin(slope) * mid + RT * .55, sgn * Math.cos(slope) * mid);
    r.castShadow = r.receiveShadow = true; house.add(r);
  });
  const ridge = new THREE.Mesh(new THREE.BoxGeometry(HW + 1.05, .26, .5), roofM); ridge.position.y = HH + RISE + .38; house.add(ridge);
  const chim = new THREE.Mesh(new THREE.BoxGeometry(.8, 1.6, .8), mat(0x9a6b5c)); chim.position.set(2.6, HH + RISE + .2, -1.3); chim.castShadow = true; house.add(chim);

  // panele PV na przednim spadzie: 2 rzędy × 5
  const panelM = new THREE.MeshStandardMaterial({ color: 0x22314f, roughness: .35, metalness: .35, emissive: new THREE.Color(COL.sun), emissiveIntensity: 0 });
  const nrm = P(0, Math.cos(slope), Math.sin(slope));
  for (let r = 0; r < 2; r++) for (let c = 0; c < 5; c++) {
    const d = 1.1 + r * 1.35;                                     // odległość od okapu w górę spadu
    const base = P(-3.3 + c * 1.62, HH - .2 + Math.sin(slope) * d, half + .35 - Math.cos(slope) * d);
    const pnl = new THREE.Mesh(new THREE.BoxGeometry(1.5, .07, 1.22), panelM);
    pnl.position.copy(base).addScaledVector(nrm, RT / 2 + .1); pnl.rotation.x = slope; pnl.castShadow = true; house.add(pnl);
  }

  // okna i drzwi (świecą przy zużyciu, wieczorem mocniej)
  const winM = new THREE.MeshStandardMaterial({ color: 0x3a4a66, roughness: .2, emissive: new THREE.Color(0xffd08a), emissiveIntensity: 0 });
  const winG = new THREE.ExtrudeGeometry(rounded(1.6, 1.3, .12), { depth: .06, bevelEnabled: false });
  [-2.4, 2.4].forEach((x) => { const w = new THREE.Mesh(winG, winM); w.position.set(x, 2.5, HD / 2 + .01); house.add(w);
    const sill = new THREE.Mesh(new THREE.BoxGeometry(1.85, .1, .22), trimM); sill.position.set(x, 1.8, HD / 2 + .08); house.add(sill); });
  const sw = new THREE.Mesh(winG, winM); sw.rotation.y = -Math.PI / 2; sw.position.set(-HW / 2 - .01, 2.5, .6); house.add(sw);
  const door = new THREE.Mesh(new THREE.ExtrudeGeometry(rounded(1.15, 2.3, .1), { depth: .08, bevelEnabled: false }), mat(0x5c6f8c, { roughness: .6 }));
  door.position.set(0, 1.15, HD / 2); house.add(door);

  // ---- bateria przy prawej ścianie ----
  const batt = new THREE.Group(); batt.position.set(HW / 2 + .75, 0, .9); house.add(batt);
  const bBody = new THREE.Mesh(new THREE.ExtrudeGeometry(rounded(1.0, 2.4, .14), { depth: 1.2, bevelEnabled: true, bevelSize: .04, bevelThickness: .04, bevelSegments: 2 }), mat(0xf4f6f9, { roughness: .5 }));
  bBody.position.set(0, 1.2, -.6); bBody.castShadow = true; batt.add(bBody);
  const slot = new THREE.Mesh(new THREE.BoxGeometry(.3, 1.9, .02), mat(0x1a2233)); slot.position.set(0, 1.2, .66); batt.add(slot);
  const lvlM = new THREE.MeshBasicMaterial({ color: new THREE.Color(COL.batt).multiplyScalar(1.3), toneMapped: false });
  const lvl = new THREE.Mesh(new THREE.BoxGeometry(.22, 1, .02), lvlM); lvl.position.set(0, .3, .68); batt.add(lvl);

  // ---- słup sieci (prosty, w rogu kafelka) i przewód do domu ----
  const poleM = mat(0x8b95a7, { roughness: .6, metalness: .2 });
  const pole = new THREE.Group(); pole.position.set(-9.6, 0, -5.6); scene.add(pole);
  const shaft = new THREE.Mesh(new THREE.CylinderGeometry(.13, .2, 8.4, 10), poleM); shaft.position.y = 4.2; shaft.castShadow = true; pole.add(shaft);
  const arm = new THREE.Mesh(new THREE.BoxGeometry(2.4, .16, .16), poleM); arm.position.y = 7.9; arm.castShadow = true; pole.add(arm);
  [-1, 1].forEach((s) => { const ins = new THREE.Mesh(new THREE.CylinderGeometry(.09, .09, .35, 8), mat(0xdfe6ee)); ins.position.set(s * 1, 8.12, 0); pole.add(ins); });
  const POLE_TOP = P(-8.6, 8.25, -5.6), EAVE = P(house.position.x - HW / 2 - .1, HH + .2, house.position.z - .4);
  const sag = P(lerp(POLE_TOP.x, EAVE.x, .5), lerp(POLE_TOP.y, EAVE.y, .5) - .9, lerp(POLE_TOP.z, EAVE.z, .5));
  const wireC = new THREE.QuadraticBezierCurve3(POLE_TOP, sag, EAVE);
  const wire = new THREE.Mesh(new THREE.TubeGeometry(wireC, 40, .04, 6), mat(0x2a3140)); scene.add(wire);

  // ---- ogród: dróżka i krzewy (oszczędnie) ----
  const path = new THREE.Mesh(new THREE.BoxGeometry(1.4, .04, 4.6), mat(0xd9d4c9)); path.position.set(house.position.x, .02, house.position.z + HD / 2 + 2.3); path.receiveShadow = true; scene.add(path);
  const bushM = mat(0x4f7d5f);
  [[-10.2, 6.6, .9], [-4.4, 6.9, .6], [10.4, -6.2, .8]].forEach(([x, z, s]) => {
    const b = new THREE.Mesh(new THREE.IcosahedronGeometry(s, 1), bushM); b.position.set(x, s * .8, z); b.castShadow = true; scene.add(b); });

  // ---- słońce / księżyc nad makietą ----
  const orbM = new THREE.MeshBasicMaterial({ color: 0xffd27a, toneMapped: false });
  const orb = new THREE.Mesh(new THREE.SphereGeometry(.75, 24, 16), orbM); scene.add(orb);
  const haloM = new THREE.SpriteMaterial({ map: haloTex(), color: 0xffc86a, transparent: true, opacity: .6, depthWrite: false, blending: THREE.AdditiveBlending });
  const halo = new THREE.Sprite(haloM); halo.scale.setScalar(5); scene.add(halo);

  // ---- przepływy energii: krótkie, świecące kreski płynące po krzywej ----
  const houseP = (x, y, z) => P(house.position.x + x, y, house.position.z + z);
  const roofPt = houseP(-.2, HH + 1.3, 1.9), homePt = houseP(0, 2.75, half + .18);
  const inWall = houseP(-HW / 2 - .15, 3.2, half - .4), frontL = houseP(-HW / 2 + .3, 3.4, half + .18), frontR = houseP(HW / 2 - .3, 2.4, half + .18);
  const battTop = houseP(HW / 2 + .75, 2.55, .9), battIn = houseP(HW / 2 + .2, 1.5, .9);
  const gutterL = houseP(-HW / 2 - .1, HH + .05, half + .5), gutterR = houseP(HW / 2 + .4, HH + .05, half + .5);
  const wireIn = [POLE_TOP, sag, EAVE];
  const C = (...pts) => new THREE.CatmullRomCurve3(pts, false, "catmullrom", .2);
  const PATHS = {
    "grid>home": C(...wireIn, inWall, frontL, homePt),
    "grid>batt": C(...wireIn, gutterL, gutterR, battTop),
    "sun>home": C(roofPt, houseP(-.2, HH + .15, half + .6), houseP(-.1, HH - .4, half + .2), homePt),
    "sun>batt": C(roofPt, houseP(2.8, HH + .9, 2.6), gutterR, battTop),
    "sun>grid": C(roofPt, houseP(-2.8, HH + .9, 2.6), gutterL, ...[...wireIn].reverse()),
    "batt>home": C(battIn, houseP(HW / 2 + .3, 2.2, half + .1), frontR, homePt),
    "batt>grid": C(battTop, gutterR, gutterL, ...[...wireIn].reverse()),
  };
  // Czytelność (18 gru): grube, świecące „rury” z ciemnym obrysem (widać je też w dzień na jasnym tle)
  // i wyraźne kreski płynące w kierunku przepływu.
  const MAXP = 40, flows = {}, dashG = new THREE.CapsuleGeometry(.13, .5, 3, 8);
  function makeFlow(c, color) {
    const m = new THREE.InstancedMesh(dashG, new THREE.MeshBasicMaterial({ color: new THREE.Color(color).multiplyScalar(1.35), toneMapped: false }), MAXP);
    m.frustumCulled = false; m.count = 0; m.renderOrder = 3; scene.add(m);
    const back = new THREE.Mesh(new THREE.TubeGeometry(c, 140, .15, 8), new THREE.MeshBasicMaterial({ color: 0x0a1020, transparent: true, opacity: 0, depthWrite: false }));
    back.renderOrder = 1; scene.add(back);
    const tube = new THREE.Mesh(new THREE.TubeGeometry(c, 140, .075, 8), new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0, toneMapped: false, depthWrite: false }));
    tube.renderOrder = 2; scene.add(tube);
    tube.userData.back = back;
    return { curve: c, mesh: m, tube, back, w: 0, phase: Math.random(), len: c.getLength() };
  }
  const flowOn = (f) => { f.tube.material.opacity = f.w ? .7 : 0; f.back.material.opacity = f.w ? .45 : 0; };
  Object.entries(PATHS).forEach(([k, c]) => { flows[k] = makeFlow(c, /grid$/.test(k) ? COL.export : COL[k.split(">")[0]]); });

  // ---- urządzenia (Eddi / bojler, samochód, gniazdka…) przy domu – każde z własnym przewodem od domu ----
  const DEV_COL = { ciepla_woda: 0xff8a5c, ev: 0x7c9bff, pompa_ciepla: 0xff6b7a, ogrzewanie: 0xff9f43, gniazdko: 0xb7c2d3 };
  const SLOTS = [P(-7.6, 0, 2.2), P(7.6, 0, 6.2), P(-7.6, 0, 6.2), P(10.2, 0, 1.2)];
  const devs = new Map();                                       // id → {group, flow}
  function buildDevice(kat) {
    const g = new THREE.Group();
    if (kat === "ciepla_woda") {                                // zbiornik ciepłej wody z grzałką
      const tank = new THREE.Mesh(new THREE.CylinderGeometry(.9, .9, 2.6, 28), mat(0xf2f5f8, { roughness: .45 })); tank.position.y = 1.3; g.add(tank);
      const cap = new THREE.Mesh(new THREE.SphereGeometry(.9, 28, 12, 0, Math.PI * 2, 0, Math.PI / 2), mat(0xf2f5f8, { roughness: .45 })); cap.position.y = 2.6; g.add(cap);
      const band = new THREE.Mesh(new THREE.CylinderGeometry(.93, .93, .5, 28), new THREE.MeshBasicMaterial({ color: 0xff8a5c, toneMapped: false })); band.position.y = .8; g.add(band);
      g.userData.glow = band.material; g.userData.top = P(0, 3.4, 0);
    } else if (kat === "ev") {                                  // samochód i ładowarka
      const body = new THREE.Mesh(new THREE.BoxGeometry(3.6, .8, 1.8), mat(0x5b6f9a, { roughness: .45, metalness: .2 })); body.position.y = .75; g.add(body);
      const cab = new THREE.Mesh(new THREE.BoxGeometry(2, .7, 1.6), mat(0x2b3550, { roughness: .2 })); cab.position.set(-.2, 1.45, 0); g.add(cab);
      [[-1.1, .9], [1.1, .9], [-1.1, -.9], [1.1, -.9]].forEach(([x, z]) => { const w = new THREE.Mesh(new THREE.CylinderGeometry(.36, .36, .26, 16), mat(0x1c2230));
        w.rotation.x = Math.PI / 2; w.position.set(x, .36, z); g.add(w); });
      const post = new THREE.Mesh(new THREE.BoxGeometry(.4, 1.6, .3), mat(0xeef1f5)); post.position.set(2.4, .8, -.6); g.add(post);
      const led = new THREE.Mesh(new THREE.BoxGeometry(.06, .5, .16), new THREE.MeshBasicMaterial({ color: 0x7c9bff, toneMapped: false })); led.position.set(2.62, 1.1, -.6); g.add(led);
      g.userData.glow = led.material; g.userData.top = P(2.4, 1.7, -.6);
    } else {                                                     // inne urządzenie: mała skrzynka z lampką
      const box = new THREE.Mesh(new THREE.BoxGeometry(1.2, 1.2, 1.2), mat(0xeef1f5, { roughness: .5 })); box.position.y = .6; g.add(box);
      const led = new THREE.Mesh(new THREE.BoxGeometry(.5, .12, .02), new THREE.MeshBasicMaterial({ color: DEV_COL[kat] || 0xb7c2d3, toneMapped: false })); led.position.set(0, .9, .61); g.add(led);
      g.userData.glow = led.material; g.userData.top = P(0, 1.3, 0);
    }
    g.traverse((o) => { if (o.isMesh) o.castShadow = o.receiveShadow = true; });
    return g;
  }
  function setDevices(list) {
    const want = (list || []).slice(0, SLOTS.length), key = want.map((d) => d.id + ":" + d.kategoria).join(",");
    if (key !== setDevices.key) {
      setDevices.key = key;
      devs.forEach((d) => { scene.remove(d.group, d.flow.mesh, d.flow.tube, d.flow.back);
        [d.group, d.flow.mesh, d.flow.tube, d.flow.back].forEach((o) => o.traverse((x) => { x.geometry?.dispose?.(); x.material?.dispose?.(); })); });
      devs.clear();
      want.forEach((d, i) => {
        const g = buildDevice(d.kategoria), at = SLOTS[i]; g.position.copy(at);
        if (at.x > 0 && d.kategoria !== "ev") g.rotation.y = -Math.PI / 2;   // skrzynka bokiem do domu
        scene.add(g); g.updateMatrixWorld(true);
        const top = g.localToWorld(g.userData.top.clone()), from = houseP(at.x < 0 ? -HW / 2 : HW / 2, 1.2, Math.min(half - .3, at.z - house.position.z));
        const mid = P((from.x + top.x) / 2, Math.max(from.y, top.y) + 1.2, (from.z + top.z) / 2);
        const fl = makeFlow(C(homePt, from, mid, top), DEV_COL[d.kategoria] || 0xb7c2d3);
        devs.set(d.id, { group: g, flow: fl });
      });
    }
    want.forEach((d) => { const x = devs.get(d.id); if (!x) return; x.flow.w = (d.w || 0) > 15 ? d.w : 0;
      flowOn(x.flow); x.group.userData.glow.opacity = 1;
      x.group.userData.glow.color.set(DEV_COL[d.kategoria] || 0xb7c2d3).multiplyScalar(x.flow.w ? 1.4 : .35); });
  }

  let st = { pv: 0, dom: 0, bateria: 0, soc: 50, time: new Date(), rise: null, set: null, edges: [], devices: [] };
  const tmp = new THREE.Object3D(), up = P(0, 1, 0), tng = new THREE.Vector3();

  function apply() {
    const rise = st.rise || new Date(new Date(st.time).setHours(8, 30, 0, 0)), set = st.set || new Date(new Date(st.time).setHours(16, 0, 0, 0));
    const d = dayPhase(st.time, rise, set);
    // słońce po łuku nad makietą (wschód z lewej, zachód z prawej); w nocy księżyc wysoko z tyłu
    const ang = Math.PI * clamp(d.up ? d.p : .5, 0, 1);
    const orbPos = d.up ? P(-Math.cos(ang) * 12.5, 2.5 + Math.sin(ang) * 4.5, -8) : P(9, 10.5, -10);
    orb.position.copy(orbPos); halo.position.copy(orbPos);
    orbM.color.set(d.up ? (d.dusk > .5 ? 0xffa25a : 0xffd27a) : 0xe6ecff);
    haloM.color.set(d.up ? 0xffc86a : 0x9fb3ff); haloM.opacity = d.up ? .55 : .35; halo.scale.setScalar(d.up ? 5.5 : 4);
    key.position.copy(orbPos).setY(Math.max(orbPos.y, 9)).multiplyScalar(2); key.target.position.set(0, 0, 0);
    key.color.set(d.up ? (d.dusk > .4 ? 0xffc08a : 0xfff4e2) : 0xaabdff);
    key.intensity = d.up ? lerp(1.4, 2.4, d.high) : .7;
    hemi.intensity = d.up ? 1.15 : .55; hemi.color.set(d.up ? 0xe4ecff : 0x8ea2d6); hemi.groundColor.set(d.up ? 0x404858 : 0x1c2234);
    tileTopM.color.set(d.up ? 0x7aa487 : 0x4c6a5a);
    // tło okna sceny: dzień / zmierzch / noc (spokojny gradient za makietą)
    host.style.setProperty("--h3-bg", d.up
      ? (d.dusk > .35 ? "radial-gradient(120% 90% at 50% 0%,#f4b48a 0%,#8a8fb8 45%,#3a4a72 100%)" : "radial-gradient(120% 90% at 50% 0%,#cfe4ff 0%,#9fc1e8 45%,#6f93c4 100%)")
      : "radial-gradient(120% 90% at 50% 0%,#2a3a66 0%,#141d38 55%,#0b1124 100%)");
    host.dataset.day = d.up ? "1" : "0";
    // dom: panele, okna, bateria
    const pv = Math.max(0, st.pv || 0), dom = Math.max(0, st.dom || 0);
    panelM.emissiveIntensity = pv > 40 ? .12 + Math.min(.75, pv / 4000) : 0;
    winM.emissiveIntensity = d.up ? Math.min(.25, dom / 8000) : .55 + Math.min(1.1, dom / 1500);
    const soc = clamp(st.soc ?? 0, 0, 100) / 100, h = Math.max(.03, 1.8 * soc);
    lvl.scale.y = h; lvl.position.y = .3 + h / 2;
    Object.values(flows).forEach((f) => { f.w = 0; });
    (st.edges || []).forEach(([a, b, w]) => { const f = flows[a + ">" + b]; if (f && w > 15) f.w = w; });
    Object.values(flows).forEach(flowOn);
    setDevices(st.devices);
  }

  let raf = 0, last = performance.now(), visible = true, alive = true;
  function frame(t) {
    raf = 0; if (!alive) return;
    const dt = Math.min(.05, (t - last) / 1000); last = t;
    controls.update();
    [...Object.values(flows), ...[...devs.values()].map((d) => d.flow)].forEach((f) => {
      if (!f.w) { f.mesh.count = 0; return; }
      const n = Math.round(clamp(f.len * 1.1, 8, MAXP)), speed = (1.2 + 2.2 * Math.log10(1 + f.w / 80)) / f.len;
      if (!REDUCED) f.phase = (f.phase + dt * speed) % 1;
      f.mesh.count = n;
      for (let i = 0; i < n; i++) { const u = (f.phase + i / n) % 1;
        tmp.position.copy(f.curve.getPointAt(u)); f.curve.getTangentAt(u, tng);
        tmp.quaternion.setFromUnitVectors(up, tng);
        tmp.scale.setScalar(Math.min(1, Math.sin(Math.PI * u) * 4));
        tmp.updateMatrix(); f.mesh.setMatrixAt(i, tmp.matrix); }
      f.mesh.instanceMatrix.needsUpdate = true;
    });
    renderer.render(scene, camera);
    placeTags();
    if (visible) raf = requestAnimationFrame(frame);
  }
  // ---- małe etykiety z mocą przy aktywnych elementach (słońce, sieć, bateria, dom, urządzenia) ----
  const tagBox = document.createElement("div"); tagBox.className = "h3tags"; host.appendChild(tagBox);
  const tagEls = {};
  const ANCH = { sun: houseP(-.2, HH + RISE + 1.7, .6), grid: P(POLE_TOP.x - 1.6, 4.6, POLE_TOP.z + 1.2),
    batt: houseP(HW / 2 + .75, 4.0, .9), home: houseP(0, .2, half + 2.2) };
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
        el.innerHTML = "<i></i>"; el.appendChild(document.createTextNode(v.t)); }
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
  function resize() {
    const w = host.clientWidth || 600, h = host.clientHeight || 360, a = w / h;
    const H = Math.max(9.2, 14.9 / a);   // pół wysokości kadru – makieta zawsze cała (szerokość ~ ±14), na telefonie większa
    Object.assign(camera, { left: -H * a, right: H * a, top: H, bottom: -H }); camera.updateProjectionMatrix();
    renderer.setSize(w, h, false); kick();
  }
  const ro = new ResizeObserver(resize); ro.observe(host); resize();
  const io = new IntersectionObserver(([e]) => { visible = e.isIntersecting && !document.hidden; kick(); }); io.observe(host);
  const onVis = () => { visible = !document.hidden; kick(); };
  document.addEventListener("visibilitychange", onVis);

  return {
    set(next) { st = { ...st, ...next }; apply(); kick(); },
    destroy() {
      alive = false; cancelAnimationFrame(raf); ro.disconnect(); io.disconnect(); document.removeEventListener("visibilitychange", onVis);
      controls.dispose(); renderer.dispose();
      scene.traverse((o) => { o.geometry?.dispose?.(); const m = o.material; (Array.isArray(m) ? m : [m]).forEach((x) => { x?.map?.dispose?.(); x?.dispose?.(); }); });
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
