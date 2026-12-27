// Use a disposable Studio process. Generates two test clips and a soundtrack with real FFmpeg.
import assert from "node:assert/strict";
import {execFileSync} from "node:child_process";
import {createHash, randomUUID} from "node:crypto";
import {mkdir, readFile, writeFile} from "node:fs/promises";
import {dirname, extname, join, resolve} from "node:path";

const [url, ffmpeg, directory] = process.argv.slice(2);
const origin = new URL(url);
assert.match(origin.origin, /^http:\/\/127\.0\.0\.1:[0-9]+$/);
assert.notEqual(origin.port, "8190", "Use a separate Studio with throwaway project data.");
const work = resolve(directory);
await mkdir(work, {recursive: true});
const firstClip = join(work, "first.mp4");
const nextClip = join(work, "second.webm");
const soundtrack = join(work, "music.wav");
const still = join(work, "still.png");
const anamorphic = join(work, "anamorphic.mp4");
const sha = bytes => createHash("sha256").update(bytes).digest("hex");
const newId = () => randomUUID().replaceAll("-", "");

function ff(...args) {
  return execFileSync(ffmpeg, ["-hide_banner", "-loglevel", "error", "-nostdin", ...args], {
    windowsHide: true, timeout: 30000,
  });
}

ff("-y", "-f", "lavfi", "-i",
  "color=c=red:s=320x180:r=30:d=1.6,drawbox=x=0:y=50:w=320:h=80:color=blue:t=fill:enable='gte(t,0.35)'",
  "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1.6",
  "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", firstClip);
ff("-y", "-f", "lavfi", "-i", "color=c=green:s=160x280:r=24:d=2",
  "-c:v", "libvpx-vp9", "-pix_fmt", "yuv420p", nextClip);
ff("-y", "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000:duration=2",
  "-c:a", "pcm_s16le", soundtrack);
ff("-y", "-f", "lavfi", "-i", "color=c=white:s=320x180", "-frames:v", "1", still);
ff("-y", "-f", "lavfi", "-i", "color=c=red:s=720x576:r=30:d=1",
  "-vf", "setsar=64/45", "-c:v", "libx264", "-pix_fmt", "yuv420p", anamorphic);

async function request(path, status, options) {
  const response = await fetch(origin.origin + path, {signal: AbortSignal.timeout(60000), ...options});
  const body = await response.json();
  assert.equal(response.status, status, JSON.stringify(body));
  return body;
}

function post(payload) {
  return {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload)};
}

async function importMedia(project, name, path) {
  const bytes = await readFile(path);
  const {asset} = await request(project.href + "api/project-assets?name=" + encodeURIComponent(name), 201, {
    method: "POST", headers: {"Content-Type": "application/octet-stream"}, body: bytes,
  });
  assert.equal(asset.sha256, sha(bytes));
  return asset;
}

const {project} = await request("/api/projects", 201, post({kind: "film", name: "Film Montage QA"}));
const {project: game} = await request("/api/projects", 201, post({kind: "game", name: "Film isolation QA"}));
const first = await importMedia(project, "Перший кадр.mp4", firstClip);
const next = await importMedia(project, "Друга сцена.webm", nextClip);
const audio = await importMedia(project, "Музика.wav", soundtrack);
const other = await importMedia(game, "Other.mp4", firstClip);
const scope = project.href + "api/film";
assert.deepEqual((await request(scope, 200)), {
  cut: {fps: "24", ratio: "16:9", scenes: [], audio: null}, revision: null, export: null,
});
assert.equal((await request(game.href + "api/film", 404)).code, "film_project_required");
const {sources} = await request(scope + "/sources", 200);
assert.deepEqual(new Set(sources.map(source => source.id)), new Set([first.id, next.id, audio.id]));
assert.ok(sources.every(source => source.url.startsWith(project.href + "media/")));

const cut = {
  fps: "30000/1001", ratio: "16:9",
  scenes: [
    {id: newId(), assetId: first.id, startFrame: 12, endFrame: 42, title: "Заголовок 100%: %{title}",
      subtitle: "Перший кадр"},
    {id: newId(), assetId: next.id, startFrame: 0, endFrame: 24, title: "", subtitle: "Друга сцена"},
  ],
  audio: {assetId: audio.id, startFrame: 3, offsetFrame: 18, gain: 80},
};
const wrong = structuredClone(cut);
wrong.scenes[0].assetId = other.id;
assert.equal((await request(scope, 404, post({cut: wrong, expectedRevision: null}))).code, "film_source_missing");
const invalidTrim = structuredClone(cut);
invalidTrim.scenes[0].endFrame = 70;
const invalid = await request(scope, 200, post({cut: invalidTrim, expectedRevision: null}));
assert.equal((await request(scope + "/export", 422, post({revision: invalid.revision}))).code, "film_clip_range");
assert.equal((await request(scope, 200)).export, null);

const saved = await request(scope, 200, post({cut, expectedRevision: invalid.revision}));
assert.deepEqual(saved.cut, cut);
assert.equal((await request(scope, 409, post({cut, expectedRevision: invalid.revision}))).code, "revision_conflict");
assert.equal((await request(scope + "/export", 409, post({revision: invalid.revision}))).code, "revision_conflict");
const {export: output} = await request(scope + "/export", 200, post({revision: saved.revision}));
assert.equal(output.frames, 54);
assert.equal(output.fps, "30000/1001");
assert.equal(output.width, 1280);
assert.equal(output.height, 720);
assert.equal((await request(scope + "/export", 200, post({revision: saved.revision}))).export.id, output.id);
assert.deepEqual((await request(scope, 200)).export, output);

const response = await fetch(origin.origin + output.url);
assert.equal(response.status, 200);
const bytes = Buffer.from(await response.arrayBuffer());
assert.equal(bytes.length, output.bytes);
assert.equal(sha(bytes), output.sha256);
const target = join(work, "Montage-QA.mp4");
await writeFile(target, bytes);
const range = await fetch(origin.origin + output.url, {headers: {Range: "bytes=0-63"}});
assert.equal(range.status, 206);
assert.deepEqual(Buffer.from(await range.arrayBuffer()), bytes.subarray(0, 64));
await request(game.href + output.url.slice(project.href.length), 404);
const srt = (await (await fetch(origin.origin + output.subtitleUrl)).text()).replaceAll("\r\n", "\n");
assert.match(srt, /00:00:00,000 --> 00:00:01,001\nПерший кадр/);
assert.match(srt, /00:00:01,001 --> 00:00:01,802\nДруга сцена/);
await writeFile(join(work, "Montage-QA.srt"), srt);

function pixel(seconds) {
  return ff("-ss", seconds, "-i", target, "-frames:v", "1",
    "-vf", "crop=2:2:(iw-2)/2:(ih-2)/2,scale=1:1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-");
}
const blue = pixel("0.12");
const green = pixel("1.35");
assert.ok(blue[2] > blue[0] + 120 && blue[2] > blue[1] + 120, "Cut must start on the blue part of clip one.");
assert.ok(green[1] > green[2] + 75 && green[1] > green[0] + 75, "The second scene must play after the cut.");
for (const y of [25, 610]) {
  const textRegion = ff("-ss", "0.12", "-i", target, "-frames:v", "1",
    "-vf", `crop=768:96:(iw-768)/2:${y}`, "-f", "rawvideo", "-pix_fmt", "rgb24", "-");
  let whitePixels = 0;
  for (let i = 0; i < textRegion.length; i += 3) {
    if (textRegion[i] > 232 && textRegion[i + 1] > 232 && textRegion[i + 2] > 232) whitePixels += 1;
  }
  assert.ok(whitePixels > 50, "Title and subtitle should each be visible in the rendered video.");
}

function tones(seconds) {
  const rate = 48000;
  const pcm = ff("-ss", seconds, "-i", target, "-vn", "-t", "0.10", "-ac", "1",
    "-ar", String(rate), "-f", "f32le", "-");
  return [440, 880].map(frequency => {
    let sine = 0, cosine = 0;
    for (let i = 0; i < pcm.length / 4; i += 1) {
      const amplitude = pcm.readFloatLE(i * 4);
      const angle = 2 * Math.PI * frequency * i / rate;
      sine += amplitude * Math.sin(angle);
      cosine += amplitude * Math.cos(angle);
    }
    return Math.hypot(sine, cosine) * 8 / pcm.length;
  });
}
const beforeMusic = tones("0.15");
const duringMix = tones("0.72");
const afterCut = tones("1.3");
assert.ok(beforeMusic[0] > .04 && beforeMusic[1] < .01, "Clip one sound should play before the soundtrack.");
assert.ok(duringMix[0] > .04 && duringMix[1] > .03, "Both audio sources must be present in the mix.");
assert.ok(afterCut[0] < .01 && afterCut[1] > .03, "The soundtrack should continue through the silent clip.");

const image = await importMedia(project, "Still.png", still);
const portrait = {
  fps: "25", ratio: "9:16",
  scenes: [{id: newId(), assetId: image.id, startFrame: 0, endFrame: 10, title: "", subtitle: ""}],
  audio: null,
};
const portraitRevision = await request(scope, 200, post({cut: portrait, expectedRevision: saved.revision}));
assert.deepEqual(portraitRevision.export, output, "Saving another cut retains the previous successful movie.");
const {export: portraitExport} = await request(scope + "/export", 200, post({revision: portraitRevision.revision}));
assert.equal(portraitExport.frames, 10);
assert.equal(portraitExport.width, 720);
assert.equal(portraitExport.height, 1280);
assert.equal(portraitExport.subtitleUrl, null);

const stretch = await importMedia(project, "Anamorphic.mp4", anamorphic);
const fullScene = {
  fps: "30000/1001", ratio: "16:9",
  scenes: [{id: newId(), assetId: stretch.id, startFrame: 0, endFrame: 30, title: "", subtitle: ""}],
  audio: null,
};
const fullRevision = await request(scope, 200, post({cut: fullScene, expectedRevision: portraitRevision.revision}));
const {export: fullExport} = await request(scope + "/export", 200, post({revision: fullRevision.revision}));
assert.equal(fullExport.frames, 30, "A full one-second 30 fps source yields 30 frames at 30000/1001.");
const wide = join(work, "Anamorphic-QA.mp4");
const wideResponse = await fetch(origin.origin + fullExport.url);
assert.equal(wideResponse.status, 200);
await writeFile(wide, Buffer.from(await wideResponse.arrayBuffer()));
const edge = ff("-i", wide, "-frames:v", "1", "-vf", "crop=2:2:10:350,scale=1:1",
  "-f", "rawvideo", "-pix_fmt", "rgb24", "-");
assert.ok(edge[0] > 200 && edge[1] < 30 && edge[2] < 30, "A 16:9 anamorphic source should cover the output.");

const latest = await request(scope, 200, post({cut, expectedRevision: fullRevision.revision}));
const {export: reopened} = await request(scope + "/export", 200, post({revision: latest.revision}));
assert.equal(reopened.sha256, output.sha256, "The same written cut should render identical bytes on this engine.");
const previous = await fetch(origin.origin + output.url);
assert.equal(previous.status, 200, "The previous movie should remain available.");
assert.equal(sha(Buffer.from(await previous.arrayBuffer())), output.sha256);

const explicitDefault = await request(scope, 200, post({
  cut: {...cut, resolution: "720p"}, expectedRevision: latest.revision,
}));
assert.deepEqual(explicitDefault.cut, cut, "Explicit 720p uses the original cut format.");
assert.equal(explicitDefault.revision, latest.revision, "The default resolution does not create a new revision.");
const unsupportedResolution = await request(scope, 400, post({
  cut: {...cut, resolution: "1440p"}, expectedRevision: latest.revision,
}));
assert.equal(unsupportedResolution.code, "film_resolution");

const {project: fullHDProject} = await request("/api/projects", 201, post({kind: "film", name: "Full HD Montage QA"}));
const fullHDPath = fullHDProject.href + "api/film";
const hdSources = [
  await importMedia(fullHDProject, "First.mp4", firstClip),
  await importMedia(fullHDProject, "Second.webm", nextClip),
];
const hdAudio = await importMedia(fullHDProject, "Music.wav", soundtrack);
const fullHD = {
  fps: "24", ratio: "16:9", resolution: "1080p",
  scenes: [
    {...cut.scenes[0], id: newId(), assetId: hdSources[0].id, startFrame: 10, endFrame: 34},
    {...cut.scenes[1], id: newId(), assetId: hdSources[1].id},
  ],
  audio: {...cut.audio, assetId: hdAudio.id},
};
const hdSaved = await request(fullHDPath, 200, post({cut: fullHD, expectedRevision: null}));
assert.deepEqual(hdSaved.cut, fullHD);
const {export: hdExport} = await request(fullHDPath + "/export", 200, post({revision: hdSaved.revision}));
assert.deepEqual([hdExport.width, hdExport.height, hdExport.fps, hdExport.frames], [1920, 1080, "24", 48]);
assert.deepEqual((await request(fullHDPath, 200)).cut, fullHD);
assert.deepEqual((await request(scope, 200)), explicitDefault, "A Full HD edit leaves the previous Film project untouched.");
const hdResponse = await fetch(origin.origin + hdExport.url);
assert.equal(hdResponse.status, 200);
const hdBytes = Buffer.from(await hdResponse.arrayBuffer());
assert.equal(sha(hdBytes), hdExport.sha256);
const hdFile = join(work, "Full-HD-QA.mp4");
await writeFile(hdFile, hdBytes);
const probe = join(dirname(ffmpeg), "ffprobe" + extname(ffmpeg));
const streams = JSON.parse(execFileSync(probe, [
  "-v", "error", "-show_entries", "stream=codec_name,width,height,avg_frame_rate,nb_frames", "-of", "json", hdFile,
], {encoding: "utf8", windowsHide: true, timeout: 10000})).streams;
const hdVideo = streams.find(stream => stream.codec_name === "h264");
assert.deepEqual([hdVideo.width, hdVideo.height, hdVideo.avg_frame_rate, hdVideo.nb_frames], [1920, 1080, "24/1", "48"]);
assert.ok(streams.some(stream => stream.codec_name === "aac"));

const manifest = {project, cut, export: reopened, beforeMusic, duringMix, afterCut,
  fullHD: {project: fullHDProject, cut: fullHD, export: hdExport}};
await writeFile(join(work, "Montage-QA.json"), JSON.stringify(manifest, null, 2));
console.log(JSON.stringify({project: project.id, media: reopened.url, frames: reopened.frames,
  bytes: reopened.bytes, sha256: reopened.sha256, beforeMusic, duringMix, afterCut, fullHD: hdExport}));
