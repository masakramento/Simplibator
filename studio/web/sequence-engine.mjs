// All timeline values are beats except audio clip offsets, which are seconds.
const patches = {
  piano: {program: 0, partials: [1, .38, .2, .08, .045], attack: .005, decay: .4, sustain: .26, release: .1},
  bass: {program: 33, partials: [1, .31, .12, .09], attack: .008, decay: .12, sustain: .72, release: .055},
  lead: {program: 80, partials: [1, .1, .33, .05, .18, 0, .1], attack: .012, decay: .08, sustain: .8, release: .06},
  pad: {program: 89, partials: [1, .24, .12, .15, .12, .04], attack: .22, decay: .32, sustain: .78, release: .32},
};
const clamp = (n, low, high) => Math.min(high, Math.max(low, n));
const velocity = note => note.velocity ?? 100;
const MAX_NOTES = 20000;
const RATE = 44100;
const MAX_SECONDS = 600;

function requireRange(value, min, max) {
  if (!Number.isFinite(value) || value < min || value > max) throw new RangeError("Invalid sequencer value.");
}

function timeline(song, start, end) {
  requireRange(song.bpm, 40, 240);
  requireRange(song.beats, 4, 1024);
  requireRange(start, 0, song.beats);
  requireRange(end, start, song.beats);
  if (start === end || !Array.isArray(song.tracks) || song.tracks.length > 32) throw new RangeError("Invalid sequence.");
  let count = 0, clips = 0;
  for (const track of song.tracks) {
    if (!Object.hasOwn(patches, track.instrument) && !["drums", "audio"].includes(track.instrument)) {
      throw new RangeError("Unknown instrument.");
    }
    requireRange(track.volume ?? 1, 0, 2);
    requireRange(track.pan ?? 0, -1, 1);
    for (const note of track.notes ?? []) {
      if (++count > MAX_NOTES || !Number.isInteger(note.pitch) || !Number.isInteger(velocity(note))) {
        throw new RangeError("Invalid MIDI note or too many notes.");
      }
      requireRange(note.pitch, 0, 127);
      requireRange(velocity(note), 0, 127);
      requireRange(note.at, 0, song.beats);
      requireRange(note.duration, Number.MIN_VALUE, song.beats - note.at + 1e-8);
    }
    for (const clip of track.clips ?? []) {
      if (++clips > 2048) throw new RangeError("Too many clips.");
      requireRange(clip.at, 0, song.beats);
      requireRange(clip.duration, Number.MIN_VALUE, song.beats - clip.at + 1e-8);
      requireRange(clip.gain ?? 1, 0, 2);
      requireRange(clip.offset ?? 0, 0, 1800);
      requireRange(clip.fadeIn ?? 0, 0, clip.duration);
      requireRange(clip.fadeOut ?? 0, 0, clip.duration);
    }
  }
  return 60 / song.bpm;
}

// One cycle per timbre and harmonic limit. Seeking advances the phase as well as the envelope.
function tone(ctx, cache, instrument, hz) {
  const patch = patches[instrument];
  const count = Math.min(patch.partials.length, Math.floor(ctx.sampleRate / (2 * hz)));
  const key = instrument + count;
  if (!cache.has(key)) {
    const table = ctx.createBuffer(1, 512, ctx.sampleRate);
    const data = table.getChannelData(0);
    for (let h = 1; h <= count; h++) {
      for (let i = 0; i < data.length; i++) {
        data[i] += patch.partials[h - 1] * Math.sin(2 * Math.PI * h * i / data.length);
      }
    }
    cache.set(key, table);
  }
  return cache.get(key);
}

function drum(ctx, cache, pitch) {
  const kind = pitch <= 36 ? "kick" : [38, 40].includes(pitch) ? "snare"
    : [41, 43, 45, 47, 48, 50].includes(pitch) ? "tom" : pitch === 46 || pitch >= 49 ? "open" : "hat";
  if (!cache.has(kind)) {
    const seconds = {kick: .48, tom: .31, snare: .24, hat: .085, open: .5}[kind];
    const buffer = ctx.createBuffer(1, Math.ceil(ctx.sampleRate * seconds), ctx.sampleRate);
    const data = buffer.getChannelData(0);
    let seed = 43, last = 0;
    for (let i = 0; i < data.length; i++) {
      const t = i / ctx.sampleRate;
      seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
      const noise = seed / 2147483648 - 1;
      const wave = kind === "kick" || kind === "tom"
        ? Math.sin(2 * Math.PI * ((kind === "kick" ? 51 : 118) * t + 3 * (1 - Math.exp(-42 * t))))
        : kind === "snare" ? .68 * noise + .32 * Math.sin(2 * Math.PI * 185 * t) : .42 * (noise - last);
      data[i] = wave * Math.exp(-7 * t / seconds);
      last = noise;
    }
    cache.set(kind, buffer);
  }
  return cache.get(kind);
}

function envelope(param, points, from, to, when, gain) {
  function value(t) {
    for (let i = 1; i < points.length; i++) {
      const [x, a] = points[i - 1], [y, b] = points[i];
      if (t <= y) return a + (b - a) * (t - x) / (y - x);
    }
    return points.at(-1)[1];
  }
  param.setValueAtTime(gain * value(from), when);
  for (const [t, level] of points) {
    if (t > from && t < to) param.linearRampToValueAtTime(gain * level, when + (t - from));
  }
  param.linearRampToValueAtTime(gain * value(to), when + (to - from));
}

function fades(length, attack, release) {
  const scale = Math.min(1, length / (attack + release || length));
  const points = [[0, attack ? 0 : 1]];
  if (attack) points.push([attack * scale, 1]);
  if (length - release * scale > points.at(-1)[0]) points.push([length - release * scale, 1]);
  if (release) points.push([length, 0]);
  return points;
}

function noteShape(patch, length) {
  const attack = Math.min(patch.attack, length * .35);
  const release = length - Math.min(patch.release, length * .35);
  const decay = Math.min(attack + patch.decay, release);
  const points = [[0, 0], [attack, 1], [decay, patch.sustain]];
  if (release > decay) points.push([release, patch.sustain]);
  points.push([length, 0]);
  return points;
}

export function render(ctx, song, buffers, start = 0, end = song.beats) {
  const beat = timeline(song, start, end);
  const solo = song.tracks.some(t => t.solo);
  const cache = new Map(), active = new Set(), buses = [], events = [];
  let timer;
  function stop() {
    clearInterval(timer);
    for (const source of active) {
      source.stop();
      source.disconnect();
    }
    active.clear();
    for (const bus of buses.splice(0)) bus.disconnect();
  }
  try {
    for (const track of song.tracks) {
      if (track.mute || (solo && !track.solo) || track.volume === 0) continue;
      const bus = ctx.createGain(), pan = ctx.createStereoPanner();
      bus.gain.value = track.volume ?? 1;
      pan.pan.value = track.pan ?? 0;
      bus.connect(pan);
      pan.connect(ctx.destination);
      buses.push(pan);
      const audio = track.instrument === "audio";
      for (const event of (audio ? track.clips : track.notes) ?? []) {
        if (event.at >= end || event.at + event.duration <= start) continue;
        const time = (event.at - start) * beat;
        let length = event.duration * beat, offset = 0, rate = 1, loop = false, buffer, points;
        let gain = velocity(event) / 127;
        if (audio) {
          buffer = buffers.get(event.file);
          if (!buffer) throw new Error("Missing audio clip.");
          offset = event.offset ?? 0;
          if (!(offset >= 0 && offset < buffer.duration)) throw new RangeError("Invalid clip offset.");
          length = Math.min(length, buffer.duration - offset);
          points = fades(length, (event.fadeIn ?? 0) * beat, (event.fadeOut ?? 0) * beat);
          gain = event.gain ?? 1;
        } else if (track.instrument === "drums") {
          buffer = drum(ctx, cache, event.pitch);
          length = Math.min(length, buffer.duration);
          points = fades(length, .001, .008);
          gain *= .58;
        } else {
          const hz = 440 * 2 ** ((event.pitch - 69) / 12);
          buffer = tone(ctx, cache, track.instrument, hz);
          rate = hz * buffer.duration;
          loop = true;
          points = noteShape(patches[track.instrument], length);
          gain *= .18;
        }
        const to = Math.min(length, (end - event.at) * beat);
        if (to + time > 0) events.push({bus, buffer, time, offset, to, rate, loop, points, gain});
      }
    }
    events.sort((a, b) => a.time - b.time);
    // Keep long live sessions bounded. Offline rendering needs all events up front.
    const origin = ctx.currentTime;
    const ahead = typeof ctx.startRendering === "function" || events.length < 512 ? Infinity : 3;
    let index = 0;
    function schedule() {
      const now = ctx.currentTime - origin;
      while (index < events.length && events[index].time <= now + ahead) {
        const {bus, buffer, time, offset, to, rate, loop, points, gain} = events[index++];
        const from = Math.max(0, now - time);
        if (from >= to) continue;
        const when = origin + Math.max(now, time);
        const source = ctx.createBufferSource(), level = ctx.createGain();
        source.buffer = buffer;
        source.loop = loop;
        source.playbackRate.value = rate;
        envelope(level.gain, points, from, to, when, gain);
        source.connect(level);
        level.connect(bus);
        source.onended = () => active.delete(source);
        source.start(when, loop ? (from * rate) % buffer.duration : offset + from);
        source.stop(when + (to - from));
        active.add(source);
      }
      if (index === events.length) clearInterval(timer);
    }
    schedule();
    if (index < events.length) timer = setInterval(schedule, 250);
    stop.origin = origin;
    return stop;
  } catch (error) {
    stop();
    throw error;
  }
}

export function encodeWav(buffer) {
  const {sampleRate, length, numberOfChannels: channels} = buffer;
  if (![1, 2].includes(channels) || !Number.isInteger(sampleRate) || !Number.isInteger(length)
      || sampleRate < 8000 || sampleRate > 192000 || length < 1 || length > MAX_SECONDS * sampleRate
      || length * channels > MAX_SECONDS * 48000 * 2) throw new RangeError("Unsupported WAV size or format.");
  const size = length * channels * 2;
  const data = new DataView(new ArrayBuffer(44 + size));
  const u16 = (offset, value) => data.setUint16(offset, value, true);
  const u32 = (offset, value) => data.setUint32(offset, value, true);
  const tag = (offset, text) => new Uint8Array(data.buffer, offset, 4).set(new TextEncoder().encode(text));
  tag(0, "RIFF"); u32(4, size + 36); tag(8, "WAVE"); tag(12, "fmt ");
  u32(16, 16); u16(20, 1); u16(22, channels); u32(24, sampleRate);
  u32(28, sampleRate * channels * 2); u16(32, channels * 2); u16(34, 16);
  tag(36, "data"); u32(40, size);
  for (let c = 0; c < channels; c++) {
    const channel = buffer.getChannelData(c);
    for (let i = 0; i < length; i++) {
      const sample = clamp(channel[i], -1, 1);
      data.setInt16(44 + 2 * (i * channels + c), Math.round(sample * (sample < 0 ? 32768 : 32767)), true);
    }
  }
  return new Blob([data.buffer], {type: "audio/wav"});
}

export async function mixWav(song, buffers, start = 0, end = song.beats) {
  const seconds = timeline(song, start, end) * (end - start);
  if (seconds > MAX_SECONDS) throw new RangeError("Select up to ten minutes of audio.");
  const ctx = new OfflineAudioContext(2, Math.max(1, Math.round(seconds * RATE)), RATE);
  render(ctx, song, buffers, start, end);
  return encodeWav(await ctx.startRendering());
}

const PPQ = 960;
const u16 = n => [n >> 8 & 255, n & 255];
const u32 = n => [...u16(n >>> 16), ...u16(n)];
function variable(n) {
  const bytes = [n & 127];
  while (n >>= 7) bytes.unshift(128 | (n & 127));
  return bytes;
}

function name(value, fallback) {
  const clean = String(value ?? "").replace(/[\p{C}\p{Z}<>]/gu, " ").trim();
  return [...clean].slice(0, 80).join("") || fallback;
}

function title(value) {
  const bytes = new TextEncoder().encode(value);
  return [0, 255, 3, ...variable(bytes.length), ...bytes];
}

// Standard MIDI File 1. Muting a part in the mixer does not discard its editable notes.
export function writeMidi(song) {
  timeline(song, 0, song.beats);
  const tracks = song.tracks.filter(track => track.instrument !== "audio" && track.notes?.some(velocity));
  if (!tracks.length) throw new RangeError("No MIDI notes to export.");
  const tempo = Math.round(60000000 / song.bpm);
  const last = Math.round(song.beats * PPQ);
  const out = [77, 84, 104, 100, ...u32(6), 0, 1, ...u16(tracks.length + 1), ...u16(PPQ)];
  function chunk(bytes, tick) {
    bytes.push(...variable(last - tick), 255, 47, 0);
    out.push(77, 84, 114, 107, ...u32(bytes.length));
    for (const byte of bytes) out.push(byte);
  }
  chunk([...title(name(song.name, "Studio")), 0, 255, 81, 3, tempo >> 16, ...u16(tempo)], 0);
  let melodic = 0, percussion = 0;
  for (const track of tracks) {
    const drums = track.instrument === "drums";
    const slot = drums ? 9 : melodic % 15;
    const channel = drums ? 9 : slot >= 9 ? slot + 1 : slot;
    const port = drums ? percussion++ : Math.floor(melodic++ / 15);
    const bytes = [...title(name(track.name, track.instrument)), 0, 255, 33, 1, port];
    if (!drums) bytes.push(0, 192 | channel, patches[track.instrument].program);
    bytes.push(0, 176 | channel, 7, Math.round(Math.min(1, track.volume ?? 1) * 127),
               0, 176 | channel, 10, Math.round(((track.pan ?? 0) + 1) * 63.5));
    const events = [];
    for (const note of track.notes) {
      if (!velocity(note)) continue;
      const on = Math.min(last - 1, Math.round(note.at * PPQ));
      const off = Math.max(on + 1, Math.round((note.at + note.duration) * PPQ));
      events.push([on, note.pitch, velocity(note)], [off, note.pitch, 0]);
    }
    events.sort((a, b) => a[0] - b[0] || Number(!!a[2]) - Number(!!b[2]));
    let tick = 0;
    for (const [at, pitch, strength] of events) {
      bytes.push(...variable(at - tick), (strength ? 144 : 128) | channel, pitch, strength);
      tick = at;
    }
    chunk(bytes, tick);
  }
  return Uint8Array.from(out);
}

function check(ok) {
  if (!ok) throw new RangeError("Invalid, unsupported or oversized MIDI file.");
}

function instrument(channel, program) {
  if (channel === 9) return "drums";
  if (program >= 32 && program < 40) return "bass";
  if (program >= 80 && program < 88) return "lead";
  if (program >= 88 && program < 96) return "pad";
  return "piano";
}

// SMF 0 and 1, metrical time. Flatten tempo changes onto Studio's single BPM grid.
export function readMidi(arrayBuffer) {
  check(arrayBuffer instanceof Uint8Array || arrayBuffer instanceof ArrayBuffer);
  const data = arrayBuffer instanceof Uint8Array ? arrayBuffer : new Uint8Array(arrayBuffer);
  check(data.length >= 14 && data.length <= 8 * 1024 * 1024);
  let pos = 0, limit = data.length;
  function byte() {
    check(pos < limit);
    return data[pos++];
  }
  const word = () => byte() * 256 + byte();
  const long = () => word() * 65536 + word();
  function delta() {
    let value = 0;
    for (let i = 0; i < 4; i++) {
      const next = byte();
      value = value * 128 + (next & 127);
      if (next < 128) return value;
    }
    check(false);
  }
  check(long() === 0x4d546864 && long() === 6);
  const format = word(), count = word(), ppq = word();
  check(((format === 0 && count === 1) || (format === 1 && count > 0 && count <= 128))
    && ppq > 0 && ppq < 32768);
  const tempos = [{tick: 0, us: 500000}], tracks = [];
  let songName = "", total = 0, events = 0, last = 0;
  for (let t = 0; t < count; t++) {
    check(long() === 0x4d54726b);
    const length = long();
    limit = pos + length;
    check(length > 0 && limit <= data.length);
    let tick = 0, running = 0, ended = false, label = "";
    const channels = new Map(), pending = new Map();
    while (pos < limit) {
      check(++events <= 250000);
      tick += delta();
      const first = byte();
      if (first === 255 || first === 240 || first === 247) {
        running = 0;
        const type = first === 255 ? byte() : -1;
        const n = delta();
        check(pos + n <= limit);
        if (type === 47) {
          check(n === 0 && pos === limit);
          ended = true;
        } else if (type === 3) {
          label = name(new TextDecoder().decode(data.subarray(pos, pos + Math.min(n, 512))), "");
        } else if (type === 81) {
          check(n === 3 && tempos.length < 8192);
          const us = data[pos] * 65536 + data[pos + 1] * 256 + data[pos + 2];
          check(us > 0);
          tempos.push({tick, us});
        }
        pos += n;
        continue;
      }
      if (first >= 128) running = first;
      check(running >= 128 && running < 240);
      const type = running >> 4, channel = running & 15;
      const a = first < 128 ? first : byte(), b = type === 12 || type === 13 ? 0 : byte();
      check(a < 128 && b < 128);
      if (!channels.has(channel)) channels.set(channel, {notes: [], program: 0, volume: 1, pan: 0});
      const part = channels.get(channel);
      if (!part.notes.length) {
        if (type === 12) part.program = a;
        if (type === 11 && a === 7) part.volume = b / 127;
        if (type === 11 && a === 10) part.pan = (b - 64) / (b < 64 ? 64 : 63);
      }
      const key = channel * 128 + a;
      if (type === 9 && b) {
        check(++total <= MAX_NOTES);
        const note = {pitch: a, at: tick, velocity: b};
        part.notes.push(note);
        if (!pending.has(key)) pending.set(key, {notes: [], head: 0});
        pending.get(key).notes.push(note);
      } else if ((type === 8 || type === 9) && pending.has(key)) {
        const queue = pending.get(key);
        const note = queue.notes[queue.head++];
        note.end = Math.max(note.at + 1, tick);
        if (queue.head === queue.notes.length) pending.delete(key);
      }
    }
    check(ended && !pending.size);
    if (t === 0) songName = label;
    last = Math.max(last, tick);
    for (const [channel, part] of channels) {
      if (!part.notes.length) continue;
      check(tracks.length < 32);
      const voice = instrument(channel, part.program);
      tracks.push({id: crypto.randomUUID(), name: label || voice, instrument: voice, volume: part.volume,
        pan: part.pan, mute: false, solo: false, notes: part.notes, clips: []});
    }
    limit = data.length;
  }
  check(pos === limit && tracks.length > 0);
  tempos.sort((a, b) => a.tick - b.tick);
  const initial = tempos.findLast(x => x.tick === 0).us;
  const bpm = clamp(Math.round(60000000 / initial * 100) / 100, 40, 240);
  const base = clamp(initial, 250000, 1500000);
  let prev = {tick: 0, beat: 0, step: 0};
  for (const change of tempos) {
    change.beat = prev.beat + (change.tick - prev.tick) * prev.step;
    change.step = change.us / base / ppq;
    prev = change;
  }
  function at(tick) {
    let lo = 0, hi = tempos.length;
    while (hi > lo + 1) {
      const mid = (lo + hi) >> 1;
      if (tempos[mid].tick <= tick) lo = mid;
      else hi = mid;
    }
    return tempos[lo].beat + (tick - tempos[lo].tick) * tempos[lo].step;
  }
  let beats = at(last);
  for (const track of tracks) for (const note of track.notes) {
    note.at = at(note.at);
    const end = at(note.end);
    note.duration = end - note.at;
    check(note.duration > 0);
    beats = Math.max(beats, end);
    delete note.end;
  }
  check(beats <= 1024 + 1e-9);
  return {name: songName || "MIDI", bpm, beats: Math.max(4, Math.ceil(beats - 1e-9)), tracks};
}
