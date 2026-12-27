// Isometric rehearsal for the bridge map. Positions are in the same axes as Godot.
const WIDTH = 850, HEIGHT = 460;
const unit = 58;
const TAU = Math.PI * 2;
const project = (x, y, z) => [WIDTH / 2 + (x + z * .58) * unit, 263 + (z * .54 - x * .09 - y * 1.07) * unit];

export const targets = {
  map: [["map", "Карта біля струмка"]],
  object: [["bridge", "Місток"], ["lantern-a", "Ліхтар A"], ["lantern-b", "Ліхтар B"]],
  character: [["hero-a", "Герой A"], ["hero-b", "Герой B"]],
};

function targetPositions(time, heroX) {
  const bridgeHeight = Math.abs(heroX) < 1.98 ? Math.max(.55, .75 + .28 * (1 - (heroX / 2) ** 2)) : .55;
  return {
    map: [0, .72, -1.7], bridge: [.05, 1.25, 0],
    "lantern-a": [-2.55, .98 + .12 * Math.sin(time * 1.7), -.89],
    "lantern-b": [2.55, .98, -.89],
    "hero-a": [heroX, bridgeHeight + .365, .05], "hero-b": [2.7, .94, 1.65],
  };
}

function bonePosition(vector, bone, phase) {
  const [x, y, z] = vector;
  if (bone === "head") return [x, y + .45 + .028 * Math.sin(phase), z];
  if (bone === "right_hand") return [x + .28 + .07 * Math.cos(phase), y + .08 + .22 * Math.sin(phase), z + .03];
  return vector;
}

export function effectOrigin(positions, effect, time) {
  const at = positions[effect.instance] || positions.map;
  const phase = time * 2.5 + (effect.instance === "hero-b" ? Math.PI / 2 : 0);
  const [x,y,z] = bonePosition(at, effect.bone, phase);
  let [dx,dy,dz] = effect.offset;
  if (effect.bone === "right_hand") {
    const angle = -.36 * Math.sin(phase);
    [dx,dy] = [dx * Math.cos(angle) - dy * Math.sin(angle), dx * Math.sin(angle) + dy * Math.cos(angle)];
  }
  if (effect.instance === "lantern-a") {
    const angle = time * .45;
    [dx,dz] = [dx * Math.cos(angle) + dz * Math.sin(angle), dz * Math.cos(angle) - dx * Math.sin(angle)];
  }
  return [x + dx, y + dy, z + dz];
}

function poly(c, vertices, color) {
  c.beginPath();
  vertices.forEach((v, i) => i ? c.lineTo(...project(...v)) : c.moveTo(...project(...v)));
  c.closePath();
  c.fillStyle = color;
  c.fill();
}

function box(c, x, y, z, w, h, d, color) {
  const a = [x,y,z], b = [x+w,y,z], f = [x,y,z+d], g = [x+w,y,z+d];
  const top = ([p,q,r]) => [p,q+h,r];
  poly(c, [f,g,top(g),top(f)], color[0]);
  poly(c, [b,g,top(g),top(b)], color[1]);
  poly(c, [top(a),top(b),top(g),top(f)], color[2]);
}

function disc(c, x, y, radius, color) {
  c.beginPath();
  c.fillStyle = color;
  c.arc(x,y,radius,0,TAU);
  c.fill();
}

function landscape(c, time) {
  const sky = c.createLinearGradient(0,0,0,HEIGHT);
  sky.addColorStop(0,"#202d33");
  sky.addColorStop(1,"#10191c");
  c.fillStyle = sky;
  c.fillRect(0,0,WIDTH,HEIGHT);
  c.strokeStyle = "#cedbd812";
  c.lineWidth = 1;
  for (let i = 0; i < 20; i++) {
    const y = 30 + i * 22;
    c.beginPath();
    c.moveTo(0,y);
    c.lineTo(WIDTH,y);
    c.stroke();
  }
  box(c,-1.65,.04,-3.05,3.3,.23,6.1,["#15586a","#1a5764","#4b99ac"]);
  box(c,-4.15,-.06,-3.05,2.52,.6,6.1,["#3b5049","#4d6151","#698368"]);
  box(c,1.63,-.06,-3.05,2.52,.6,6.1,["#3b5049","#4d6151","#698368"]);
  for (let i = 0; i < 15; i++) {
    const z = -2.94 + ((i * .46 + time * .16) % 5.8);
    const x = -1.44 + ((i * .89) % 2.9);
    const [px,py] = project(x,.28,z);
    c.strokeStyle = "#a3dce66c";
    c.beginPath();
    c.moveTo(px,py);
    c.lineTo(px+13+(i%3)*7,py-3);
    c.stroke();
  }
  for (const [x,z,scale] of [[-3.6,-1.9,1],[-3.15,1.9,.74],[2.7,-2.35,.76],[3.48,2.02,.57]]) {
    box(c,x,.54,z,.23,1.25*scale,.23,["#6c5948","#81684b","#a18a5d"]);
    box(c,x-.30,.65+scale*.72,z-.29,.84,scale*.86,.82,["#32534d","#496951","#75966d"]);
  }
  for (let i = 0; i < 11; i++) {
    const x = -1.94 + i * .352;
    const h = .69 + .30 * (1 - (x / 2) ** 2);
    box(c,x,h-.12,-.52,.333,.15,1.04,["#875840","#9e6b4b",i%2?"#c68d60":"#bc8258"]);
  }
  for (const z of [-.52,.47]) {
    for (const x of [-1.8,1.64]) box(c,x,.71,z,.14,.74,.13,["#7b4b36","#996448","#bd8150"]);
    box(c,-1.8,1.39,z,3.59,.09,.13,["#905e42","#996448","#d79e6a"]);
  }
}

function actors(c, positions, time) {
  for (const id of ["lantern-a", "lantern-b"]) {
    const [x,y,z] = positions[id];
    const color = id.endsWith("a") ? ["#8b612c","#9e7335","#e2b365"] : ["#527289","#598aa0","#93c8e2"];
    box(c,x-.13,y-.15,z-.11,.26,.3,.22,color);
  }
  for (const [i,id] of ["hero-a","hero-b"].entries()) {
    const at = positions[id];
    const [x,y] = project(...at);
    const phase = time*2.5+i*Math.PI/2;
    const [hx,hy] = project(...bonePosition(at,"head",phase));
    const [rx,ry] = project(...bonePosition(at,"right_hand",phase));
    c.lineWidth = 15;
    c.lineCap = "round";
    c.strokeStyle = i ? "#b0a9f3" : "#ee785f";
    c.beginPath();
    c.moveTo(x+1,y+12);
    c.lineTo(x,y-12);
    c.stroke();
    c.lineWidth = 5;
    c.beginPath();
    c.moveTo(x,y-3);
    c.lineTo(rx,ry);
    c.stroke();
    disc(c,rx,ry,5,i ? "#fdddb1" : "#ffc29e");
    disc(c,hx,hy,10,i ? "#ffbb6d" : "#ffdc9e");
  }
}

function paintParticles(c, effect, origin, time) {
  const [ox,oy,oz] = origin;
  const [px,py] = project(...origin);
  const s = effect.size;
  c.save();
  c.globalCompositeOperation = "screen";
  c.shadowColor = effect.color;
  c.shadowBlur = 12 * s;
  if (effect.preset === "aura") {
    c.strokeStyle = effect.color;
    c.lineWidth = 2;
    c.beginPath();
    c.ellipse(px,py,23*s,9*s,-.12,0,TAU);
    c.stroke();
  }
  for (let i = 0; i < effect.rate; i++) {
    const seed = (i * .61803398875) % 1;
    const angle = i * 2.399 + time * .42;
    const progress = (time / 2 + seed) % 1;
    const sparks = effect.preset === "sparks";
    const distance = sparks ? .54 * progress : .14 + .38 * seed;
    const y = sparks ? progress*(2.7-2.5*progress) : .22 * Math.sin(angle*1.45) + (seed-.5)*.5;
    const position = project(ox+s*Math.cos(angle)*distance,oy+s*y,oz+s*Math.sin(angle)*distance);
    c.globalAlpha = (sparks ? .88 * (1 - progress) : .32 + .64 * Math.sin(Math.PI * progress)) * .95;
    disc(c,...position,Math.max(.8,s*(1.2+seed*1.5)),effect.color);
  }
  c.restore();
}

export function preview(canvas, read) {
  const c = canvas.getContext("2d");
  let time = 0, previous = null;
  function frame(now) {
    const {effect, position, paused} = read();
    if (!paused && previous !== null) time += Math.min(.05, (now - previous) / 1000);
    previous = now;
    const positions = targetPositions(time,position);
    landscape(c,time);
    actors(c,positions,time);
    const origin = effectOrigin(positions,effect,time);
    if (effect.enabled) paintParticles(c,effect,origin,time);
    const [x,y] = project(...origin);
    c.strokeStyle = "#f1e7ffcc";
    c.lineWidth = 1.25;
    c.beginPath();
    c.arc(x,y,10,0,TAU);
    c.moveTo(x-15,y);
    c.lineTo(x-8,y);
    c.moveTo(x+8,y);
    c.lineTo(x+15,y);
    c.stroke();
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);
}
