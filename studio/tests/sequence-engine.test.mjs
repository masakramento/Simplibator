import assert from "node:assert/strict";
import {test} from "node:test";
import {encodeWav, mixWav, readMidi, render, writeMidi} from "../web/sequence-engine.mjs";

const note = (at, pitch = 60, duration = 1, velocity = 100) => ({at, pitch, velocity, duration});
const track = (instrument, notes = [], extra = {}) => ({
  instrument, name: instrument, notes, clips: [], volume: 1, pan: 0, mute: false, solo: false, ...extra,
});
const song = (...tracks) => ({name: "Тест", bpm: 120, beats: 16, tracks});
const clip = {file: "fake.wav", at: 2, offset: .25, duration: 8, fadeIn: 2, fadeOut: 2, gain: .5};

test("Type 1 MIDI round-trips tempo, song length, UTF-8 track names and five instruments", () => {
  const input = song(...["piano", "bass", "lead", "pad", "drums"].map((kind, i) =>
    track(kind, [note(.125, 61 + i, .75, 43), note(6.5, 65, 1.5, 127)])), track("audio"));
  input.bpm = 137;
  input.tracks[0].name = "Клавіші";
  input.tracks[3].mute = true;
  input.tracks[1].pan = -1;
  input.tracks[2].pan = 1;
  const bytes = writeMidi(input);
  assert.ok(bytes instanceof Uint8Array);
  assert.equal(new TextDecoder().decode(bytes.slice(0, 4)), "MThd");
  const result = readMidi(bytes.buffer);
  assert.equal(result.bpm, input.bpm);
  assert.equal(result.name, input.name);
  assert.equal(result.beats, 16);
  assert.equal(result.tracks.length, 5);
  assert.equal(new Set(result.tracks.map(t => t.id)).size, 5);
  for (const [i, t] of result.tracks.entries()) {
    const ref = input.tracks[i];
    assert.match(t.id, /^[a-f\d-]{36}$/);
    assert.equal(t.instrument, ref.instrument);
    assert.equal(t.name, ref.name);
    assert.equal(t.pan, ref.pan);
    assert.deepEqual(t.notes, ref.notes);
    assert.deepEqual(t.clips, []);
  }
});

function smf(events, division = 96) {
  return Uint8Array.of(77, 84, 104, 100, 0, 0, 0, 6, 0, 0, 0, 1, 0, division,
    77, 84, 114, 107, 0, 0, 0, events.length, ...events);
}
const eot = [0, 255, 47, 0];

test("Type 0 splits channels and respects running status, note-on zero and tempo changes", () => {
  const data = smf([0, 192, 34, 0, 144, 48, 80, 0, 52, 70, 96, 48, 0, 0, 52, 0,
    0, 255, 81, 3, 15, 66, 64, 0, 153, 36, 90, 96, 137, 36, 0, ...eot]);
  const result = readMidi(data);
  assert.equal(result.bpm, 120);
  assert.equal(result.tracks[0].instrument, "bass");
  assert.equal(result.tracks[1].instrument, "drums");
  assert.deepEqual(result.tracks[0].notes, [note(0, 48, 1, 80), note(0, 52, 1, 70)]);
  assert.deepEqual(result.tracks[1].notes, [note(1, 36, 2, 90)]);
});

test("MIDI rejects truncation, invalid running status, unresolved notes, bad lengths and unsupported timing", () => {
  const file = writeMidi(song(track("piano", [note(0)])));
  for (let i = 0; i < file.length; i++) assert.throws(() => readMidi(file.slice(0, i)), RangeError);
  for (const data of [smf([0, 48, 100, ...eot]), smf([0, 144, 48, 127, ...eot]),
    smf([0, 144, 48, 128, ...eot]), smf([0, 255, 3, 120, ...eot]), smf([0, 255, 81, 0, ...eot]),
    smf([128, 128, 128, 128, 0, ...eot]), smf(eot, 0), smf(eot), new Uint8Array(0)]) {
    assert.throws(() => readMidi(data), RangeError);
  }
  const smpte = file.slice();
  smpte[12] = 128;
  assert.throws(() => readMidi(smpte));
  assert.throws(() => writeMidi(song(track("audio"))));
  assert.throws(() => writeMidi(song(track("lead", [note(0, 128)]))));
  assert.throws(() => writeMidi(song(track("pad", [note(16)]))));
  assert.throws(() => writeMidi(song(track("bass", Array(20001).fill(note(0))))));
});

test("Large MIDI tracks and adjacent equal-pitch notes are preserved", () => {
  const notes = Array.from({length: 20000}, (_, i) => note(i / 32, 60, 1 / 32));
  const input = {...song(track("piano", notes)), beats: 1024};
  assert.deepEqual(readMidi(writeMidi(input)).tracks[0].notes, notes);
});

function audioBuffer(channels = 2, length = 8, sampleRate = 44100) {
  const data = Array.from({length: channels}, () => new Float32Array(length));
  return {length, sampleRate, numberOfChannels: channels, duration: length / sampleRate, getChannelData: c => data[c]};
}

test("Canonical PCM16 little-endian WAV clamps and interleaves without modifying samples", async () => {
  const audio = audioBuffer(2, 3, 48000);
  audio.getChannelData(0).set([-1, 0, 1]);
  audio.getChannelData(1).set([.5, -.5, 1.5]);
  const wav = encodeWav(audio);
  assert.equal(wav.type, "audio/wav");
  const view = new DataView(await wav.arrayBuffer());
  const text = offset => new TextDecoder().decode(new Uint8Array(view.buffer, offset, 4));
  assert.deepEqual([0, 8, 12, 36].map(text), ["RIFF", "WAVE", "fmt ", "data"]);
  assert.deepEqual([4, 16, 24, 28, 40].map(i => view.getUint32(i, true)), [48, 16, 48000, 192000, 12]);
  assert.deepEqual([20, 22, 32, 34].map(i => view.getUint16(i, true)), [1, 2, 4, 16]);
  assert.deepEqual(Array.from({length: 6}, (_, i) => view.getInt16(44 + 2 * i, true)),
    [-32768, 16384, 0, -16384, 32767, 32767]);
  assert.equal(audio.getChannelData(1)[2], 1.5);
  assert.equal(encodeWav(audioBuffer(1, 7)).size, 58);
  assert.throws(() => encodeWav(audioBuffer(3)));
  assert.throws(() => encodeWav({...audio, length: 1e9}));
});

function param() {
  return {points: [], setValueAtTime(value, t) { this.points.push([value, t]); },
    linearRampToValueAtTime(value, t) { this.points.push([value, t]); }};
}
function node() {
  return {connect(to) { this.to = to; }, disconnect() { this.closed = true; }};
}
class FakeContext {
  sampleRate = 44100;
  destination = {};
  currentTime = 0;
  sources = [];
  createGain() { return {...node(), gain: param()}; }
  createStereoPanner() { return {...node(), pan: param()}; }
  createBuffer = audioBuffer;
  createBufferSource() {
    const source = {...node(), playbackRate: {}, start(...args) { this.begin = args; }, stop(time) { this.end = time; }};
    this.sources.push(source);
    return source;
  }
}

test("Seeking a clip preserves offset seconds, beat fades, selection end, pan, volume, solo and mute", () => {
  const ctx = new FakeContext();
  ctx.currentTime = 10;
  const input = song(track("audio", [], {clips: [clip], volume: .45, pan: -.3, solo: true}),
    track("lead", [note(4)]), track("bass", [note(4)], {solo: true, mute: true}));
  const stop = render(ctx, input, new Map([[clip.file, {duration: 7}]]), 3, 9);
  assert.equal(ctx.sources.length, 1);
  const [source] = ctx.sources;
  assert.deepEqual(source.begin, [10, .75]);
  assert.equal(source.end, 13);
  assert.deepEqual(source.to.gain.points, [[.25, 10], [.5, 10.5], [.5, 12.5], [.25, 13]]);
  assert.equal(source.to.to.gain.value, .45);
  assert.equal(source.to.to.to.pan.value, -.3);
  stop();
  stop();
  assert.ok(source.closed);
  assert.throws(() => render(ctx, input, new Map()), /Missing audio/);
});

test("Pitched voices and drums have independent envelopes and trim to the selection", () => {
  const ctx = new FakeContext();
  const input = song(...["piano", "bass", "lead", "pad", "drums"].map(kind =>
    track(kind, [note(0), note(2, kind === "drums" ? 36 : 69, 2), note(4)])));
  render(ctx, input, new Map(), 1, 3);
  assert.equal(ctx.sources.length, 5);
  for (const source of ctx.sources) {
    assert.deepEqual(source.begin, [.5, 0]);
    assert.ok(source.end <= 1);
    assert.equal(source.to.gain.points[0][0], 0);
    assert.ok(source.to.gain.points[1][0] > 0);
    if (source.loop) assert.equal(source.playbackRate.value, source.buffer.duration * 440);
  }
  assert.equal(ctx.sources.filter(s => s.loop).length, 4);
});

test("A held note resumes at its original phase and sustain level", () => {
  const ctx = new FakeContext();
  render(ctx, song(track("lead", [note(0, 60, 8, 127)])), new Map(), 1, 4);
  const [source] = ctx.sources;
  assert.equal(source.begin[0], 0);
  assert.equal(source.begin[1], (.5 * source.playbackRate.value) % source.buffer.duration);
  assert.deepEqual(source.to.gain.points, [[.8 * .18, 0], [.8 * .18, 1.5]]);
  assert.equal(source.end, 1.5);
});

test("Long live arrangements schedule ahead, skip elapsed notes and cancel their timer", t => {
  const ctx = new FakeContext(), notes = Array.from({length: 512}, (_, i) => note(i, 69, .25));
  let step, timer;
  t.mock.method(globalThis, "setInterval", fn => { step = fn; timer = 42; return timer; });
  t.mock.method(globalThis, "clearInterval", id => { if (id === timer) timer = null; });
  const stop = render(ctx, {...song(track("pad", notes)), beats: 512}, new Map());
  assert.equal(ctx.sources.length, 7);
  ctx.currentTime = 10;
  step();
  assert.equal(ctx.sources.length, 14);
  assert.equal(ctx.sources[7].begin[0], 10);
  stop();
  assert.equal(timer, null);
  assert.ok(ctx.sources.every(source => source.closed));
});

test("Invalid clip data does not schedule other tracks or start partial playback", () => {
  const ctx = new FakeContext();
  const input = song(track("piano", [note(0)]), track("audio", [], {clips: [{...clip, fadeOut: NaN}]}));
  assert.throws(() => render(ctx, input, new Map()), RangeError);
  assert.equal(ctx.sources.length, 0);
});

test("Offline mix uses the requested range and refuses unbounded allocation", async t => {
  class Offline extends FakeContext {
    constructor(...args) { super(); this.args = args; }
    async startRendering() { return audioBuffer(...this.args); }
  }
  const previous = globalThis.OfflineAudioContext;
  globalThis.OfflineAudioContext = Offline;
  t.after(() => previous ? globalThis.OfflineAudioContext = previous : delete globalThis.OfflineAudioContext);
  const input = song(track("lead", [note(0)]));
  const wav = await mixWav(input, new Map(), 0, 1);
  assert.equal(wav.size, 44 + 22050 * 4);
  await assert.rejects(mixWav(input, new Map(), 4, 4), RangeError);
  await assert.rejects(mixWav({...input, bpm: 40, beats: 1024}, new Map()), /ten minutes/);
});
