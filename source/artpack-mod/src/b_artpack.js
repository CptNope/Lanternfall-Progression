'use strict';
// ============================================================
//  ART PACK (test): draws the generated sprites and plays the generated music and sound
//  wherever a file exists (ART_INDEX, written by the test-build script), and falls back to
//  the game's own vector drawing and synth everywhere else. F8 switches it on and off.
//  Files live next to the game: assets/<path>.png and audio/<id>.mp3.
// ============================================================
const ART_INDEX_ = window.ART_INDEX || { files: [], anims: {}, audio: [] };   // art-index.js, written by the test server
// fixes saved by the art editor in this browser (the GitHub Pages copy has no server to save to): path -> data URL
const ART_LOCAL = (() => { try { return JSON.parse(localStorage.getItem('lanternfall-progression:edits') || '{}'); } catch (e) { return {}; } })();
for (const k in ART_INDEX_.anims) {   // an edited strip may have a different number of frames
  const j = ART_LOCAL[ART_INDEX_.anims[k].file.replace(/\.png$/, '.json')];
  if (j) try { ART_INDEX_.anims[k].frames = JSON.parse(j).frames || ART_INDEX_.anims[k].frames; } catch (e) { }
}
const ART = {
  on: !/[?&]art=off\b/.test(location.search),
  files: new Set(ART_INDEX_.files), anims: ART_INDEX_.anims, audio: new Set(ART_INDEX_.audio),
  imgs: {}, bufs: {}, decoding: {},
  blank: (() => { const c = document.createElement('canvas'); c.width = c.height = 1; return c; })(),
  // full resolution: assets/hd/<path>.webp, cut from the original 1024-px renders at 4x the game size
  hd: !/[?&]hd=0\b/.test(location.search), hdSet: new Set(), hdImgs: {},
  img(path, g) {
    if (!this.files.has(path)) return null;
    if (this.hd && this.hdSet.has(path)) {
      let h = this.hdImgs[path];
      if (!h) { const hp = 'hd/' + path.replace(/\.png$/, '.webp'); h = this.hdImgs[path] = new Image(); h.hdf = 4; h.src = ART_LOCAL[hp] || 'assets/' + hp; }
      if (h.complete && h.naturalWidth) return h;   // until it loads, the pixel version stands in
    }
    let im = this.imgs[path];
    if (!im) { im = this.imgs[path] = new Image(); im.src = ART_LOCAL[path] || 'assets/' + path; }
    if (im.complete && im.naturalWidth) return im;
    // still loading: a zero-size draw tells the tile cache this square isn't final, so it isn't cached
    if (g && g.drawImage) g.drawImage(this.blank, 0, 0, 0, 0);
    return null;
  },
};
// load every picture up front (about 16 MB locally), so maps are cached with their sprites
for (const p of ART_INDEX_.files) if (!p.startsWith('icons/')) ART.img(p);
// the full-resolution list; its pictures load as they're first drawn
fetch('assets/hd/index.json').then(r => r.ok ? r.json() : []).then(list => {
  ART.hdSet = new Set(list);
  if (ART.hd) for (const p of list) if (!p.startsWith('icons/') && ART.files.has(p)) ART.img(p);
}).catch(() => { });
// a picture's size in game pixels (an HD picture is 4x its pixel version)
const iw = im => im.naturalWidth / (im.hdf || 1), ih = im => im.naturalHeight / (im.hdf || 1);
// HD pictures are smoothed when scaled; pixel art stays crisp
(function () {
  const proto = CanvasRenderingContext2D.prototype, draw = proto.drawImage;
  proto.drawImage = function (im) {
    if (im && im.hdf) { const was = this.imageSmoothingEnabled; this.imageSmoothingEnabled = true; this.imageSmoothingQuality = 'high'; const r = draw.apply(this, arguments); this.imageSmoothingEnabled = was; return r; }
    return draw.apply(this, arguments);
  };
})();
// Draw a whole image (or one frame of a horizontal strip) with its bottom centre at (cx, by).
function artDraw(g, im, cx, by, scale, frame = 0, frames = 1, flip = false) {
  const fw = im.naturalWidth / frames, fh = im.naturalHeight, w = iw(im) / frames * scale, h = ih(im) * scale;
  g.save(); g.imageSmoothingEnabled = scale < 0.75;   // pixel art stays crisp; only small shrinks are smoothed
  g.translate(Math.round(cx), Math.round(by));
  if (flip) g.scale(-1, 1);
  g.drawImage(im, frame * fw, 0, fw, fh, -w / 2, -h, w, h);
  g.restore();
}
// A ping-pong frame for an animation strip: 0 1 2 1 0 1 2 …
function artFrame(n, t, fps = 6) { if (n <= 1) return 0; const seq = []; for (let i = 0; i < n; i++) seq.push(i); for (let i = n - 2; i > 0; i--) seq.push(i); return seq[Math.floor(t * fps) % seq.length]; }
function artAnim(key, g) { const a = ART.anims[key]; if (!a) return null; const im = ART.img(a.file, g); return im ? { im, n: a.frames } : null; }

// ---------------- characters ----------------
// Known looks, matched on their colours; any other look is a townsperson picked by its colours.
const ART_LOOKS = [
  ['arin', L => L.body === '#2e5fb8' && L.cape], ['lyra', L => L.body === '#7b3fa8'], ['oswin', L => L.body === '#e9ecf2' && L.beard],
  ['kestrel', L => L.body === '#2f6b4a' && L.hood], ['selene', L => L.body === '#3a2a5a'], ['elder', L => L.body === '#6a4a8a'],
  ['mother', L => L.body === '#a0503a'], ['guard', L => L.body === '#5a6a8a' && L.hat === 'helm'], ['heistguard', L => L.body === '#5a6a8a'],
  ['sailor', L => L.body === '#2a5a9a'], ['captain', L => L.body === '#7a3a3a'], ['dwarf', L => L.body === '#5a4a3a'],
  ['tess', L => L.body === '#c8603a'], ['yuki', L => L.body === '#e8e8f0'], ['nyx', L => L.body === '#4a1a5a'],
  ['lark', L => L.body === '#a03a2a' && L.hat === 'cap'], ['arenamaster', L => L.body === '#a03a2a' && L.beard], ['dealer', L => L.body === '#1a1a1a'],
  ['gambler', L => L.body === '#2a5a6a'], ['ysolde', L => L.body === '#1a5a6a'], ['mags', L => L.body === '#3a2a3a'],
  ['whisper', L => L.body === '#2a2a3a'], ['cael', L => L.body === '#5a4a5a'], ['priestess', L => L.body === '#e9ecf2' && L.style === 'bun'],
  ['imara', L => L.body === '#3a8a8a'], ['pell', L => L.body === '#3a3a6a'], ['wren', L => L.body === '#2a3a6a'], ['ione', L => L.body === '#5a3a3a'],
];
const ART_FOLK = ['farmer', 'merchant', 'fisher', 'smith', 'oldman', 'oldwoman', 'boy', 'girl', 'noble', 'bard', 'scholar', 'innkeeper', 'miner', 'trader', 'snowfolk', 'dockhand'];
const artLookCache = new WeakMap();
function artCharId(L) {
  if (!L || typeof L !== 'object') return null;
  let id = artLookCache.get(L);
  if (id !== undefined) return id;
  const hit = ART_LOOKS.find(([, f]) => f(L));
  if (hit) id = hit[0];
  else { let h = 0; for (const ch of JSON.stringify(L)) h = (h * 31 + ch.charCodeAt(0)) | 0; id = 'folk_' + ART_FOLK[Math.abs(h) % ART_FOLK.length]; }
  artLookCache.set(L, id);
  return id;
}
let artLastWeaponAng = null;
const _artDrawWeapon = drawWeapon;
drawWeapon = function (g, kind, x, y, ang, s) { artLastWeaponAng = ang; return _artDrawWeapon.apply(this, arguments); };
const ART_ROW = { down: 0, left: 1, right: 2, up: 3 };
const _artDrawChar = drawChar;
drawChar = function (g, L, cx, by, dir = 'down', step = 0, s = 1, pose = null, t = 0) {
  const victory = pose === 'cast' && artLastWeaponAng === 0.5;
  artLastWeaponAng = null;
  if (!ART.on) return _artDrawChar.apply(this, arguments);
  const id = artCharId(L), base = `sprites/chars/${id}/`;
  const battle = Math.abs(s - 1.42) < 0.01;
  const shadow = () => ellipse(g, cx, by - 1, 10 * s, 3 * s, 'rgba(0,0,0,.28)');
  // battle poses (cast, knocked out, victory) are their own pictures, made at battle size
  const posed = victory ? 'victory' : (pose === 'cast' || pose === 'ko') ? pose : null;
  if (posed) {
    const im = ART.img(base + posed + '.png');
    if (im) { if (posed !== 'ko') shadow(); artDraw(g, im, cx, by + (posed === 'ko' ? 2 : 0), battle ? 1 : s / 1.42 * 0.9); return; }
  }
  // big menu figures use the portrait
  if (!battle && s >= 2 && !pose) { const im = ART.img(base + 'portrait.png'); if (im) { artDraw(g, im, cx, by, s * 0.36); return; } }
  const sheet = ART.img(base + 'sheet.png');
  if (!sheet) return _artDrawChar.apply(this, arguments);
  const row = ART_ROW[dir] != null ? ART_ROW[dir] : 0;
  let col = step === 1 ? 0 : step === 2 ? 2 : 1;
  if (pose === 'attack') col = 3 + (Math.floor(t * 8) % 2);
  const k = s === 1 ? 1 : battle ? 1.5 : s * 0.75;
  shadow();
  g.save(); g.imageSmoothingEnabled = false;
  if (pose === 'ko') { g.translate(cx, by); g.rotate(dir === 'left' ? -Math.PI / 2 : Math.PI / 2); g.translate(-cx, -by + 4); }
  const f = sheet.hdf || 1;
  g.drawImage(sheet, col * 32 * f, row * 48 * f, 32 * f, 48 * f, Math.round(cx - 16 * k), Math.round(by - 47 * k), Math.round(32 * k), Math.round(48 * k));
  g.restore();
};

// ---------------- monsters ----------------
const artMonKeys = new Map(), artMonObj = new Map();
for (const id in MONSTERS) { const d = MONSTERS[id]; if (!d) continue; artMonObj.set(d, id); if (d.c && !artMonKeys.has(d.fam + '|' + d.c.join(','))) artMonKeys.set(d.fam + '|' + d.c.join(','), id); }
function artMonId(def) { return def ? artMonObj.get(def) || (def.c ? artMonKeys.get(def.fam + '|' + def.c.join(',')) : null) : null; }
const _artDrawMonster = drawMonster;
drawMonster = function (g, def, x, by, st = {}) {
  if (!ART.on) return _artDrawMonster.apply(this, arguments);
  const id = artMonId(def);
  const still = id && ART.hd && ART.hdSet.has(`sprites/monsters/${id}.png`), a = id && !still && artAnim('mon_' + id), im = a ? a.im : id && ART.img(`sprites/monsters/${id}.png`);
  if (!im) return _artDrawMonster.apply(this, arguments);
  const t = st.t || 0, sc = st.scale || 1;
  g.save();
  if (st.alpha !== undefined) g.globalAlpha = st.alpha;
  ellipse(g, x, by - 1, 26 * sc * (def.size || 1), 5 * sc * (def.size || 1), 'rgba(0,0,0,.3)');
  // a gentle breathing bob for sprites without frames of their own
  const bob = a ? 0 : Math.sin(t * 2.2) * 1.2 * sc;
  artDraw(g, im, x, by + bob, sc, a ? artFrame(a.n, t) : 0, a ? a.n : 1);
  g.restore();
};

// ---------------- scenes ----------------
const _artDrawBattleBG = drawBattleBG;
drawBattleBG = function (g, kind, t) {
  const im = ART.on && ART.img(`backgrounds/${kind}.png`);
  if (!im) return _artDrawBattleBG.apply(this, arguments);
  g.save(); g.imageSmoothingEnabled = false; g.drawImage(im, 0, 0, W, H); g.restore();
};
const _artDrawTitleArt = drawTitleArt;
drawTitleArt = function (g, t) {
  const im = ART.on && ART.img('backgrounds/title.png');
  if (!im) return _artDrawTitleArt.apply(this, arguments);
  g.save(); g.imageSmoothingEnabled = false; g.drawImage(im, 0, 0, W, H); g.restore();
};

// ---------------- the world map, towns and props ----------------
const ART_LOC = { A: 'brightwater', B: 'halden', C: 'ironhold', D: 'frostmere', E: 'mirage', F: 'aerie', G: 'lastlight', H: 'nerith',
  1: 'hollow', 2: 'shrine', 3: 'mine', 4: 'spire', 5: 'observatory', 6: 'tomb', 7: 'abyss', 8: 'embercave', 9: 'grotto', 0: 'palace', I: 'hadal' };
const _artDrawLocationIcon = drawLocationIcon;
drawLocationIcon = function (g, ch, px, py, t) {
  const im = ART.on && ART_LOC[ch] && ART.img(`sprites/map/${ART_LOC[ch]}.png`, g);
  if (!im) return _artDrawLocationIcon.apply(this, arguments);
  // the model draws these as little dioramas: leave off the rocky underside so they sit on the ground
  const sw = im.naturalWidth, sh = Math.round(im.naturalHeight * 0.8), w = iw(im), h = Math.round(ih(im) * 0.8);
  g.save(); g.imageSmoothingEnabled = false;
  ellipse(g, px + 16, py + 30, 18, 5, 'rgba(0,0,0,.22)');
  g.drawImage(im, 0, 0, sw, sh, Math.round(px + 16 - w / 2), py + 32 - h, w, h);
  g.restore();
};
const _artDrawMountain = drawMountain;
drawMountain = function (g, px, py, x, y, snowy, dark) {
  const im = ART.on && !dark && ART.img(snowy ? 'sprites/map/mountain_snow.png' : 'sprites/map/mountain.png', g);
  if (!im) return _artDrawMountain.apply(this, arguments);
  artDraw(g, im, px + 16, py + 32, 1);
};
const _artDrawMesa = drawMesa;
drawMesa = function (g, px, py, x, y) {
  const im = ART.on && ART.img('sprites/map/mesa.png', g);
  if (!im) return _artDrawMesa.apply(this, arguments);
  artDraw(g, im, px + 16, py + 32, 1);
};
const _artDrawBuilding = drawBuilding;
drawBuilding = function (g, b, ox, oy, t, theme) {
  const town = typeof Field !== 'undefined' && Field.map && Field.map.id;
  const im = ART.on && town && b.id && ART.img(`sprites/buildings/${town}/${b.id}.png`, g);
  if (!im) return _artDrawBuilding.apply(this, arguments);
  const x = b.x * TS - ox, y = b.y * TS - oy, w = b.w * TS, h = b.h * TS;
  g.save(); g.imageSmoothingEnabled = false;
  g.fillStyle = 'rgba(0,0,0,.18)'; g.fillRect(x + 6, y + h - 2, w, 6);
  g.drawImage(im, x, y, w, h);
  g.restore();
};
const _artDrawSignIcon = drawSignIcon;
drawSignIcon = function (g, s, x, y) {
  const im = ART.on && ART.img(`sprites/props/sign_${s}.png`, g);
  if (!im) return _artDrawSignIcon.apply(this, arguments);
  artDraw(g, im, x, y + 8, 1);
};
const _artDrawChest = drawChest;
drawChest = function (g, cx, by, opened) {
  const im = ART.on && ART.img(opened ? 'sprites/props/chest_open.png' : 'sprites/props/chest_closed.png', g);
  if (!im) return _artDrawChest.apply(this, arguments);
  ellipse(g, cx, by - 1, 12, 3, 'rgba(0,0,0,.3)');
  artDraw(g, im, cx, by, 1);
};
const _artDrawTorch = drawTorch;
drawTorch = function (g, x, y, t, acc) {
  const a = ART.on && artAnim('prop_torch', g);
  if (!a) return _artDrawTorch.apply(this, arguments);
  g.save(); g.globalAlpha = 0.22; circle(g, x, y - 6, 14 + Math.sin(t * 13) * 1.5, '#ffb04a'); g.restore();
  artDraw(g, a.im, x, y + 10, 1, artFrame(a.n, t, 8), a.n);
};
const _artDrawRoadLamp = drawRoadLamp;
drawRoadLamp = function (g, cx, by, lit, t) {
  const a = ART.on && lit && (artAnim('prop_roadlamp', g) || artAnim('prop_roadlamp_lit', g));
  const im = a ? a.im : ART.on && ART.img(lit ? 'sprites/props/roadlamp_lit.png' : 'sprites/props/roadlamp_unlit.png', g);
  if (!im) return _artDrawRoadLamp.apply(this, arguments);
  if (lit) { g.save(); g.globalAlpha = 0.2 + 0.06 * Math.sin(t * 3); circle(g, cx, by - 38, 22, '#ffd27a'); g.restore(); }
  artDraw(g, im, cx, by, 1, a ? artFrame(a.n, t, 5) : 0, a ? a.n : 1);
};
const _artDrawRiddleFire = drawRiddleFire;
drawRiddleFire = function (g, cx, by, solved, t) {
  const a = ART.on && solved && artAnim('prop_riddlefire', g);
  if (!a) return _artDrawRiddleFire.apply(this, arguments);
  artDraw(g, a.im, cx, by, 1, artFrame(a.n, t, 8), a.n);
};
const _artDrawHatch = drawHatch;
drawHatch = function (g, cx, by) {
  const im = ART.on && ART.img('sprites/props/hatch.png', g);
  if (!im) return _artDrawHatch.apply(this, arguments);
  artDraw(g, im, cx, by, 1);
};
const _artDrawCat = drawCat;
drawCat = function (g, cx, by, t) {
  const a = ART.on && artAnim('prop_cat');
  if (!a) return _artDrawCat.apply(this, arguments);
  artDraw(g, a.im, cx, by, 1, artFrame(a.n, t, 2), a.n);
};
const _artDrawFollowerCat = drawFollowerCat;
drawFollowerCat = function (g, sx, sy, t) {
  const a = ART.on && artAnim('prop_cat_walk');
  if (!a) return _artDrawFollowerCat.apply(this, arguments);
  artDraw(g, a.im, sx, sy, 1, artFrame(a.n, t, 6), a.n);
};
const _artDrawShip = drawShip;
drawShip = function (g, cx, by, t, dir) {
  const im = ART.on && ART.img('sprites/props/ship.png');
  if (!im) return _artDrawShip.apply(this, arguments);
  artDraw(g, im, cx, by + Math.sin(t * 2) * 1.5, 1, 0, 1, dir === 'left');
};
const _artDrawAirship = drawAirship;
drawAirship = function (g, cx, by, t, dir, flying) {
  const a = ART.on && artAnim('prop_airship');
  if (!a) return _artDrawAirship.apply(this, arguments);
  artDraw(g, a.im, cx, by - (flying ? 6 + Math.sin(t * 2) * 2 : 0), 1, artFrame(a.n, t, 10), a.n, dir === 'left');
};
const _artDrawBell = drawBell;
drawBell = function (g, cx, by, t) {
  const im = ART.on && ART.img('sprites/props/bell.png', g);
  if (!im) return _artDrawBell.apply(this, arguments);
  artDraw(g, im, cx, by, 1);
};
// trees: sized to the vector tree they replace
function artTree(file, vh) {
  return function (orig) {
    return function (g, x, y, s) {
      const im = ART.on && ART.img(file, g);
      if (!im) return orig.apply(this, arguments);
      artDraw(g, im, x, y, vh * s * 1.15 / ih(im));
    };
  };
}
drawTreeRound = artTree('sprites/props/tree_round.png', 19.5)(drawTreeRound);
const _artDrawPine = drawPine;
drawPine = function (g, x, y, s, col, colD, snow) {
  const im = ART.on && ART.img(snow ? 'sprites/props/tree_pine_snow.png' : 'sprites/props/tree_pine.png', g);
  if (!im) return _artDrawPine.apply(this, arguments);
  artDraw(g, im, x, y, 22 * s * 1.15 / ih(im));
};
drawPalm = artTree('sprites/props/palm.png', 26)(drawPalm);
drawCactus = artTree('sprites/props/cactus.png', 17)(drawCactus);
drawDeadTree = artTree('sprites/props/tree_dead.png', 24)(drawDeadTree);
// furniture: the floor is drawn by the game, the piece on top from the sprite
// (rugs, counters, tables, pews and bars run across several tiles, so the game keeps drawing those)
const ART_FURN = { B: 'bed', c: 'chair', b: 'barrel', p: 'pot', P: 'plant', x: 'crate', A: 'altar', O: 'telescope', a: 'anvil',
  Q: 'fish_tank', J: 'music_box', Z: 'cat_bed', F: 'fireplace', X: 'shelf', w: 'window', M: 'trophy_shelf' };
const ART_WALL = new Set(['F', 'X', 'w', 'M']);
// long pieces: a 3-tile strip (left end, middle, right end) picked by the neighbours; the rug is a 3x3 nine-slice
const ART_STRIP = { K: 'counter', T: 'table', W: 'pew', I: 'bars' };
function artLongPiece(g, m, c, x, y, px, py, t) {
  const im = c === 'R' ? ART.img('sprites/interior/rug_9slice.png', g) : ART.img(`sprites/interior/${ART_STRIP[c]}_strip.png`, g);
  if (!im) return false;
  const bare = Object.create(m); bare.at = (xx, yy) => (xx === x && yy === y ? '.' : m.at(xx, yy));
  _artDrawInteriorTile.call(null, g, bare, x, y, px, py, t);
  const L = m.at(x - 1, y) === c, R = m.at(x + 1, y) === c;
  g.save(); g.imageSmoothingEnabled = false;
  if (c === 'R') {
    const U = m.at(x, y - 1) === c, D = m.at(x, y + 1) === c, cw = im.naturalWidth / 3, ch = im.naturalHeight / 3;
    g.drawImage(im, (L ? (R ? 1 : 2) : 0) * cw, (U ? (D ? 1 : 2) : 0) * ch, cw, ch, px, py, TS, TS);
  } else {
    const cw = im.naturalWidth / 3, sh = im.naturalHeight, h = ih(im);
    if (!L && !R) { g.drawImage(im, 0, 0, cw / 2, sh, px, py + TS - h, TS / 2, h); g.drawImage(im, cw * 2.5, 0, cw / 2, sh, px + TS / 2, py + TS - h, TS / 2, h); }
    else g.drawImage(im, (L ? (R ? 1 : 2) : 0) * cw, 0, cw, sh, px, py + TS - h, TS, h);
  }
  g.restore();
  return true;
}
const _artDrawInteriorTile = drawInteriorTile;
drawInteriorTile = function (g, m, x, y, px, py, t) {
  const c = m.at(x, y);
  if (ART.on && (ART_STRIP[c] || c === 'R')) { if (artLongPiece(g, m, c, x, y, px, py, t)) return; }
  const name = ART.on && ART_FURN[c], im = name && ART.img(`sprites/interior/${name}.png`, g);
  if (!im) return _artDrawInteriorTile.apply(this, arguments);
  const under = ART_WALL.has(c) ? '=' : '.';
  const bare = Object.create(m); bare.at = (xx, yy) => (xx === x && yy === y ? under : m.at(xx, yy));
  _artDrawInteriorTile.call(this, g, bare, x, y, px, py, t);
  artDraw(g, im, px + 16, py + 32, 1);
};

// ---------------- ground tiles ----------------
const ART_GROUND = { grass: 'grass', snow: 'snow', desert: 'desert', sand: 'sand', ash: 'ash', ashsand: 'ashsand', q: 'blight' };
function artTile(g, file, px, py) {
  const im = ART.on && ART.img(file, g);
  if (!im) return false;
  g.save(); g.imageSmoothingEnabled = false; g.drawImage(im, px, py, TS, TS); g.restore();
  return true;
}
// call the game's own tile drawing for the details, without its flat base colour (our tile is already there)
function artOver(fn, self, args, px, py) { ART.skipFill = [px, py]; try { return fn.apply(self, args); } finally { ART.skipFill = null; } }
const _artFillGround = fillGround;
fillGround = function (g, kind, px, py, x, y, t) {
  if (ART.noGround) return;
  if (kind === 'grass' && ART.on) {   // a few variant tiles so big fields don't repeat
    const h = hash(x, y, 77), v = h < 0.18 ? 'grass_b' : null;
    if (v && artTile(g, `tiles/${v}.png`, px, py)) return;
  }
  if (ART_GROUND[kind] && artTile(g, `tiles/${ART_GROUND[kind]}.png`, px, py)) return;
  return _artFillGround.apply(this, arguments);
};
const _artDrawWater = drawWater;
drawWater = function (g, px, py, x, y, map, t) {
  if (!artTile(g, 'tiles/water.png', px, py)) return _artDrawWater.apply(this, arguments);
  return artOver(_artDrawWater, this, arguments, px, py);   // the game's moving waves and shore foam on top
};
// ---------------- world map: blended ground, scattered trees, mountain ranges ----------------
// Each square paints its own ground, then lets any higher neighbour ground spill into it along a ragged,
// stair-stepped edge (water < sand < desert < grass < blight < ash < snow), so coasts, beaches, snowlines
// and desert edges wander instead of following the grid. Forests and mountains are built from several
// small trees / peaks per square, thinned towards their edges, so they grow into their own shapes.
const ART_PRI = { water: 0, sand: 1, desert: 2, grass: 3, forest: 3.3, rock: 3.6, q: 4, ashsand: 5, ash: 6, snow: 7 };
ART_GROUND.forest = 'forest_floor'; ART_GROUND.rock = 'rock';
function artKind(m, x, y) {
  const ch = m.at(x, y);
  if (ch === undefined || isWaterCh(ch) || ch === 'b' || ch === 'x') return 'water';
  const reg = m.region ? m.region[y] && m.region[y][x] : null, k = groundOf(ch, reg);
  // woods sit on a darker forest floor and mountains on rocky ground, so both read as one shape
  if (k === 'grass' && ch === 'T' && ART.files.has('tiles/forest_floor.png')) return 'forest';
  if (k === 'grass' && ch === '^' && ART.files.has('tiles/rock.png')) return 'rock';
  return k;
}
function artKindFile(k, x, y) {
  if (k === 'water') return 'tiles/water.png';
  if (k === 'grass') { const h = hash(x, y, 77); if (h < 0.18 && ART.files.has('tiles/grass_b.png')) return 'tiles/grass_b.png'; }   // (grass_c came out a brighter green, so it's left out)
  return `tiles/${ART_GROUND[k]}.png`;
}
// a ragged edge along one side: depth (px into this square) per 4-px step, the same from both squares' point of view
function artEdge(x, y, side, step) { const ex = side === 1 ? x + 1 : x, ey = side === 2 ? y + 1 : y; return 2 * Math.round(1.5 + hash(ex * 3 + (side & 1), ey * 3 + 7, step) * 3.5); }
function artSpill(g, px, py, x, y, side, file, foam) {
  const im = ART.img(file, g); if (!im) return;
  const P = (u, d) => side === 0 ? [px + u, py + d] : side === 2 ? [px + u, py + TS - d] : side === 3 ? [px + d, py + u] : [px + TS - d, py + u];
  const pts = [P(0, 0)];
  for (let i = 0; i < 8; i++) { const d = artEdge(x, y, side, i); pts.push(P(i * 4, d), P(i * 4 + 4, d)); }
  pts.push(P(TS, 0));
  g.save(); g.beginPath(); g.moveTo(pts[0][0], pts[0][1]); for (const q of pts) g.lineTo(q[0], q[1]); g.closePath(); g.clip();
  g.imageSmoothingEnabled = false; g.drawImage(im, px, py, TS, TS);
  g.restore();
  // the edge line: foam on water, a faint shadow between grounds
  g.save(); g.strokeStyle = foam ? 'rgba(235,248,255,.8)' : 'rgba(0,0,0,.12)'; g.lineWidth = foam ? 1.5 : 1; g.lineCap = 'butt';
  g.beginPath(); g.moveTo(pts[1][0], pts[1][1]); for (let i = 2; i < pts.length - 1; i++) g.lineTo(pts[i][0], pts[i][1]); g.stroke(); g.restore();
}
function artCorner(g, px, py, cx, cy, file) {   // a small rounded nub where only the diagonal neighbour is higher
  const im = ART.img(file, g); if (!im) return;
  const X = cx ? px + TS : px, Y = cy ? py + TS : py, sx = cx ? -1 : 1, sy = cy ? -1 : 1;
  g.save(); g.beginPath(); g.moveTo(X, Y); g.lineTo(X + 6 * sx, Y); g.lineTo(X + 6 * sx, Y + 2 * sy); g.lineTo(X + 4 * sx, Y + 2 * sy); g.lineTo(X + 4 * sx, Y + 4 * sy);
  g.lineTo(X + 2 * sx, Y + 4 * sy); g.lineTo(X + 2 * sx, Y + 6 * sy); g.lineTo(X, Y + 6 * sy); g.closePath(); g.clip();
  g.imageSmoothingEnabled = false; g.drawImage(im, px, py, TS, TS); g.restore();
}
function artGround(g, m, x, y, px, py, t, own) {
  if (!artTile(g, artKindFile(own, x, y), px, py)) return false;
  const pri = ART_PRI[own], N = [[0, -1], [1, 0], [0, 1], [-1, 0]], hi = [];
  N.forEach(([dx, dy], side) => { const k = artKind(m, x + dx, y + dy); hi[side] = ART_PRI[k] > pri ? k : null; });
  hi.forEach((k, side) => { if (k) artSpill(g, px, py, x, y, side, artKindFile(k, x + N[side][0], y + N[side][1]), own === 'water'); });
  for (const [cx, cy] of [[0, 0], [1, 0], [0, 1], [1, 1]]) {
    const k = artKind(m, x + (cx ? 1 : -1), y + (cy ? 1 : -1));
    if (ART_PRI[k] > pri && !hi[cy ? 2 : 0] && !hi[cx ? 1 : 3]) artCorner(g, px, py, cx, cy, artKindFile(k, x + (cx ? 1 : -1), y + (cy ? 1 : -1)));
  }
  return true;
}
// small trees and peaks: the native world-size sprites when they exist, else the town ones at half size
function artSmall(g, file, fallback, fscale) {
  const im = ART.img(file, g); if (im) return [im, 1];
  const f = ART.img(fallback, g); return f ? [f, fscale] : null;
}
const ART_TREES = {
  T: ['sprites/world/tree_round_s.png', 'sprites/props/tree_round.png'], F: ['sprites/world/palm_s.png', 'sprites/props/palm.png'],
  P: ['sprites/world/tree_pine_snow_s.png', 'sprites/props/tree_pine_snow.png'], d: ['sprites/world/tree_dead_s.png', 'sprites/props/tree_dead.png'],
};
const ART_SPOTS = [[8, 13], [23, 11], [15, 22], [4, 31], [27, 30], [16, 33]];
function artForest(g, m, x, y, px, py, ch, reg) {
  const key = ch === 'T' && reg === 'F' ? 'F' : ch, spr = artSmall(g, ART_TREES[key][0], ART_TREES[key][1], 0.5);
  if (!spr) return false;
  const same = (dx, dy) => m.at(x + dx, y + dy) === ch;
  const L = same(-1, 0), R = same(1, 0), U = same(0, -1), D = same(0, 1);
  const spots = [];
  ART_SPOTS.forEach(([sx, sy], i) => {
    // thin the trees towards open sides, so the wood's outline is ragged
    let keep = ch === 'd' ? 0.5 : 0.92;
    if (sx < 11 && !L) keep -= 0.55; if (sx > 21 && !R) keep -= 0.55; if (sy < 16 && !U) keep -= 0.5; if (sy > 26 && !D) keep -= 0.45;
    if (hash(x, y, 40 + i) < keep) spots.push([px + sx + (hash(x, y, 50 + i) - 0.5) * 6, py + sy + (hash(x, y, 60 + i) - 0.5) * 4, i]);
  });
  if (!spots.length) spots.push([px + 16, py + 26, 0]);
  spots.sort((a, b) => a[1] - b[1]);
  for (const [sx, sy, i] of spots) {
    ellipse(g, sx, sy - 1, 6, 2, 'rgba(0,0,0,.22)');
    artDraw(g, spr[0], Math.round(sx), Math.round(sy), spr[1] * (hash(x, y, 70 + i) < 0.3 ? 0.85 : 1), 0, 1, hash(x, y, 80 + i) < 0.5);
  }
  return true;
}
function artPeaks(g, m, x, y, px, py, ch, reg) {
  const snowy = ch === 'M', dark = reg === 'H' || reg === 'C';
  const big = artSmall(g, snowy ? 'sprites/world/peak_snow_l.png' : 'sprites/world/peak_l.png', snowy ? 'sprites/map/mountain_snow.png' : 'sprites/map/mountain.png', 0.75);
  const small = artSmall(g, snowy ? 'sprites/world/peak_snow_s.png' : 'sprites/world/peak_s.png', snowy ? 'sprites/map/mountain_snow.png' : 'sprites/map/mountain.png', 0.5);
  if (!big || !small) return false;
  const mt = (dx, dy) => { const c = m.at(x + dx, y + dy); return c === '^' || c === 'M'; };
  const n = mt(-1, 0) + mt(1, 0) + mt(0, -1) + mt(0, 1);
  const peaks = [];
  if (n >= 2 || hash(x, y, 90) < 0.5) peaks.push([16 + (hash(x, y, 91) - 0.5) * 16, 27 + hash(x, y, 98) * 6, big]); else peaks.push([10 + hash(x, y, 91) * 12, 30, small]);   // jittered, so ranges don't line up in rows
  if (mt(-1, 0) && hash(x, y, 92) < 0.7) peaks.push([2, 22, small]);         // ridges join across squares
  if (mt(0, -1) && hash(x, y, 93) < 0.6) peaks.push([10 + hash(x, y, 94) * 12, 14, small]);
  if (!mt(0, 1) && hash(x, y, 95) < 0.5) peaks.push([6 + hash(x, y, 96) * 20, 33, small]);   // foothills at the foot
  peaks.sort((a, b) => a[1] - b[1]);
  g.save(); if (dark) g.filter = 'brightness(0.55) saturate(0.6)';
  for (const [sx, sy, sp] of peaks) artDraw(g, sp[0], px + sx, py + sy, sp[1], 0, 1, hash(x, y, 97 + sx) < 0.5);
  g.restore();
  return true;
}
const _artDrawWorldTile = drawWorldTile;
drawWorldTile = function (g, map, x, y, px, py, t) {
  if (!ART.on) return _artDrawWorldTile.apply(this, arguments);
  const ch = map.at(x, y), reg = map.region ? map.region[y] && map.region[y][x] : null, own = artKind(map, x, y);
  if (own === 'water' && ch !== undefined) {
    if (ch === 'b') { const im = ART.img('sprites/world/bridge.png', g); if (im) { drawWater(g, px, py, x, y, null, t); artDraw(g, im, px + 16, py + 32, 1); return; } }
    if (ch === 'x') return _artDrawWorldTile.apply(this, arguments);
    if (!artTile(g, 'tiles/water.png', px, py)) return _artDrawWorldTile.apply(this, arguments);
    artOver(_artDrawWater, this, [g, px, py, x, y, null, t], px, py);   // the game's moving wave lines, no square foam
    artGround(g, map, x, y, px, py, t, 'water');
    return;
  }
  if (!artGround(g, map, x, y, px, py, t, own)) return _artDrawWorldTile.apply(this, arguments);
  if ((ch === 'T' || ch === 'P' || ch === 'd') && artForest(g, map, x, y, px, py, ch, reg)) return;
  if ((ch === '^' || ch === 'M') && artPeaks(g, map, x, y, px, py, ch, reg)) return;
  if (ch === 'n') { const im = ART.img('sprites/world/bush.png', g); if (im) { artDraw(g, im, px + 16, py + 30, 0.75); return; } }
  // roads, location icons, mesas and cacti: the game draws those over our ground (its ground fill skipped)
  ART.noGround = true;
  try { return _artDrawWorldTile.apply(this, arguments); } finally { ART.noGround = false; }
};
// towns: paving, stone squares, fences and flowers
const ART_TOWN = { grass: 'grass', snow: 'snow', sand: 'desert', ash: 'ashsand', stone: 'town_stone' };
const _artDrawTownTile = drawTownTile;
drawTownTile = function (g, map, x, y, px, py, t) {
  if (!ART.on) return _artDrawTownTile.apply(this, arguments);
  const ch = map.at(x, y), theme = map.theme || 'grass';
  if (ch === ':' && artTile(g, `tiles/cobble_${ART_TOWN[theme] ? theme : 'grass'}.png`, px, py)) return;
  const deco = ch === 'F' ? 'fence' : ch === 'f' ? 'flowers' : null;
  if (deco) {
    const im = ART.img(`sprites/world/${deco}.png`, g);
    if (im && artTile(g, `tiles/${ART_TOWN[theme] || 'grass'}.png`, px, py)) { artDraw(g, im, px + 16, py + 32, 1); return; }
  }
  if (theme === 'stone' && artTile(g, 'tiles/town_stone.png', px, py)) return artOver(_artDrawTownTile, this, arguments, px, py);
  return _artDrawTownTile.apply(this, arguments);
};
// dungeons: wall faces, wall tops and floors per theme; stairs, pillars and crystals still drawn by the game
const _artDrawDungeonTile = drawDungeonTile;
drawDungeonTile = function (g, map, x, y, px, py, t) {
  if (!ART.on) return _artDrawDungeonTile.apply(this, arguments);
  const th = map.theme, ch = map.at(x, y), base = `tiles/dungeon/${th}_`;
  if (ch === '#' || ch === undefined) {
    const below = map.at(x, y + 1), face = below && below !== '#';
    if (!artTile(g, base + (face ? 'wall' : 'walltop') + '.png', px, py)) return _artDrawDungeonTile.apply(this, arguments);
    if (face) {
      g.fillStyle = 'rgba(0,0,0,.35)'; g.fillRect(px, py + TS - 4, TS, 4);
      if (map.torches && map.torches.has(x + ',' + y)) drawTorch(g, px + 16, py + 12, t + x, DTHEME[th] && DTHEME[th].acc);
    }
    return;
  }
  if (ch === '~' || !artTile(g, base + 'floor.png', px, py)) return _artDrawDungeonTile.apply(this, arguments);
  return artOver(_artDrawDungeonTile, this, arguments, px, py);
};
// the shrine lanterns (coloured ones keep the game's drawing)
const _artDrawLantern = drawLantern;
drawLantern = function (g, cx, by, lit, t, col) {
  const im = ART.on && (!col || col === '#ffb04a') && ART.img(lit ? 'sprites/world/shrine_lantern_lit.png' : 'sprites/world/shrine_lantern_unlit.png', g);
  if (!im) return _artDrawLantern.apply(this, arguments);
  if (lit) { g.save(); g.globalAlpha = 0.18 + 0.06 * Math.sin(t * 3); circle(g, cx, by - 26, 22, '#ffb04a'); g.restore(); }
  artDraw(g, im, cx, by, 1);
};

// ---------------- the world map screen ----------------
// worldMapView draws its title, then one square per map cell, then the markers. When the painted map exists, it
// goes down at the title and the cell squares are skipped until the first marker.
const _artText = text;
text = function (g, str, x, y, o) {
  if (ART.on && str === tl('World Map')) {
    const im = ART.img(typeof G !== 'undefined' && G.flags && G.flags.isle ? 'ui/worldmap_isle.png' : 'ui/worldmap.png');
    if (im) {
      const m = getMap('world'), sc = Math.min(600 / m.w, 384 / m.h);
      g.save(); g.imageSmoothingEnabled = true; g.drawImage(im, x, y + 26, m.w * sc, m.h * sc); g.restore();
      ART.skipCells = sc + 0.5;
    }
  }
  return _artText.apply(this, arguments);
};
const _artCircle = circle;
circle = function () { ART.skipCells = 0; return _artCircle.apply(this, arguments); };

// ---------------- Lanterns & Lies ----------------
const _artDrawCard = drawCard;
drawCard = function (g, id, x, y, s = 1, owner = 'p', veiled = false, back = false) {
  if (!ART.on) return _artDrawCard.apply(this, arguments);
  const art = back ? ART.img('cards/back.png') : veiled ? ART.img('cards/veil.png') : ART.img(`cards/${id}.png`);
  if (!art) return _artDrawCard.apply(this, arguments);
  g.save(); g.translate(x, y); g.scale(s, s); g.imageSmoothingEnabled = false;
  if (back || veiled) {
    g.save(); g.beginPath(); g.roundRect ? g.roundRect(0, 0, 76, 100, 8) : g.rect(0, 0, 76, 100); g.clip(); g.drawImage(art, 0, 0, 76, 100); g.restore();
    rrect(g, 0, 0, 76, 100, 8, null, back ? '#e8c24a' : (owner === 'p' ? '#3a6ad0' : '#c03a4a'), 2);
    if (veiled) text(g, '?', 38, 30, { size: 34, bold: true, align: 'center', color: '#e8c24a' });
    g.restore(); return;
  }
  const c = CARDS[id], fl = FLAMES[c.f], col = owner === 'p' ? '#3a6ad0' : '#c03a4a';
  rrect(g, 0, 0, 76, 100, 8, '#f4ecd8', col, 3);
  g.drawImage(art, 4, 4, 68, 64);
  rrect(g, 4, 4, 68, 64, 5, null, rgba(fl.col, 0.6), 1);
  const fe = ART.img(`cards/flame_${c.f}.png`);
  if (fe) g.drawImage(fe, 3, 3, 22, 22); else circle(g, 14, 14, 11, fl.col, OUT, 1.5);
  text(g, String(c.v), 14, 6, { size: 16, bold: true, align: 'center', color: fe ? '#fff' : '#1a1020', shadow: !!fe });
  text(g, cardName(id).length > 12 ? cardName(id).slice(0, 11) + '…' : cardName(id), 38, 72, { size: 10, align: 'center', color: '#1a1020', shadow: false });
  text(g, fl.name, 38, 85, { size: 9, align: 'center', color: shade(fl.col, -0.4), shadow: false });
  g.restore();
};
// the card table: the match screen starts by filling the screen with this colour
(function () {
  const proto = CanvasRenderingContext2D.prototype, fillRect = proto.fillRect;
  proto.fillRect = function (x, y, w, h) {
    const sk = ART.skipFill;
    if (sk && x === sk[0] && y === sk[1] && w === TS && h === TS) return;
    if (ART.skipCells && w === ART.skipCells && h === ART.skipCells) return;
    if (ART.on && x === 0 && y === 0 && w === W && h === H && this.fillStyle === '#120c20') {
      const im = ART.img('cards/table.png');
      if (im) { this.save(); this.imageSmoothingEnabled = false; this.drawImage(im, 0, 0, W, H); this.restore(); return; }
    }
    return fillRect.apply(this, arguments);
  };
})();

// (Maps with pictures are drawn directly each frame: the tile cache's dry run counts any drawImage as
// "unsure". Drawing directly measured about as fast here, and it can't go stale.)

// ---------------- music and sound ----------------
// Music and sounds load the first time they're needed; until a file is ready the game's synth plays.
const ART_JINGLE = { chest: 'jingle_chest', item: 'jingle_item', levelup: 'jingle_levelup', inn: 'jingle_inn', save: 'jingle_save', lantern: 'jingle_lantern' };
const ART_SYNTH_ONLY = new Set(['blip', 'cursor', 'ok', 'cancel', 'buzz', 'bump']);
const ART_NO_LOOP = new Set(['music_victory', 'music_gameover']);
function artBuffer(id) {
  const a = Audio_;
  if (!a.ac || !ART.audio.has(id)) return null;
  if (ART.bufs[id]) return ART.bufs[id];
  if (!ART.decoding[id]) {
    ART.decoding[id] = fetch('audio/' + id + '.mp3').then(r => r.arrayBuffer()).then(b => a.ac.decodeAudioData(b)).then(buf => {
      ART.bufs[id] = buf;
      if (id === 'music_' + a.curName && ART.on) a.play(a.curName, true);   // swap the synth for the real track
    }).catch(e => console.warn('art pack audio', id, e));
  }
  return null;
}
const _artPlay = Audio_.play;
Audio_.play = function (name, force) {
  const id = 'music_' + name, buf = ART.on && artBuffer(id);
  if (!buf) return _artPlay.call(this, name, force);
  if (!force && this.curName === name && this.cur && this.cur.art) return;
  this.curName = name;
  heardSong(name);
  this.stopMusic(true);
  const out = this.ac.createGain(); out.gain.value = 0.9; out.connect(this.musicGain);
  const src = this.ac.createBufferSource(); src.buffer = buf; src.loop = !ART_NO_LOOP.has(id);
  src.connect(out); src.start(this.ac.currentTime + 0.05);
  this.cur = { out, art: true, src };
};
const _artStopMusic = Audio_.stopMusic;
Audio_.stopMusic = function (quick) {
  const cur = this.cur;
  _artStopMusic.call(this, quick);
  if (cur && cur.src) setTimeout(() => { try { cur.src.stop(); } catch (e) { } }, 900);
};
const _artSfx = Audio_.sfx;
Audio_.sfx = function (name) {
  const id = ART_JINGLE[name] || name;
  const buf = ART.on && !ART_SYNTH_ONLY.has(name) && !this.muted && artBuffer(id);
  if (!buf) return _artSfx.call(this, name);
  const src = this.ac.createBufferSource(); src.buffer = buf; src.connect(this.sfxGain); src.start();
};
// start loading every sound once audio is unlocked, so the first plays aren't synth
const _artUnlock = Audio_.unlock;
Audio_.unlock = function () {
  _artUnlock.call(this);
  if (this.ac && !ART.warmed) { ART.warmed = true; for (const id of ART.audio) if (!id.startsWith('music_')) artBuffer(id); if (this.curName) artBuffer('music_' + this.curName); }
};

// ---------------- F8: art pack on/off ----------------
window.addEventListener('keydown', e => {
  if (e.key === 'F9') {
    e.preventDefault(); ART.hd = !ART.hd;
    if (typeof TileCache !== 'undefined' && TileCache.reset) TileCache.reset();
    if (typeof toast === 'function') toast(ART.hd ? 'Full resolution art (F9)' : 'Pixel art (F9)');
    return;
  }
  if (e.key !== 'F8') return;
  e.preventDefault();
  ART.on = !ART.on;
  if (typeof TileCache !== 'undefined' && TileCache.reset) TileCache.reset();   // redraw cached map squares in the other style
  if (typeof toast === 'function') toast(ART.on ? 'Art pack ON (F8)' : 'Art pack OFF: original vector art (F8)');
  if (Audio_.curName) Audio_.play(Audio_.curName, true);
});
// warm the image cache for what the title and first map show
['backgrounds/title.png'].forEach(p => ART.img(p));
