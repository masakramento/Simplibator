import assert from "node:assert/strict";
import {spawn} from "node:child_process";
import {createHash} from "node:crypto";
import {once} from "node:events";
import {mkdtemp, rm} from "node:fs/promises";
import {createServer} from "node:net";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {test} from "node:test";
import {setTimeout as delay} from "node:timers/promises";
import {fileURLToPath} from "node:url";

const png = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAAC0lEQVR4nGNgAAIAAAUAAen63NgAAAAASUVORK5CYII=",
  "base64",
);
const digest = body => createHash("sha256").update(body).digest("hex");
const executable = process.env.STUDIO_TEST_PYTHON || "python";
const serverPath = fileURLToPath(new URL("../server.py", import.meta.url));
const videoFixture = fileURLToPath(new URL("./video_fixture_server.py", import.meta.url));

async function unusedPort() {
  const server = createServer();
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  const port = server.address().port;
  await new Promise(resolve => server.close(resolve));
  return port;
}

async function startStudio(port, storage, entry = serverPath) {
  const child = spawn(executable, ["-B", "-X", "utf8", entry], {
    env: {
      ...process.env, STUDIO_PORT: String(port), STUDIO_DATA: join(storage, "legacy"),
      STUDIO_WORKSPACES: join(storage, "workspaces"), STUDIO_EXAMPLES: storage, STUDIO_HUB_DEV_URL: "",
    },
    stdio: ["ignore", "pipe", "pipe"],
  });
  let log = "";
  child.stdout.on("data", chunk => { log += chunk; });
  child.stderr.on("data", chunk => { log += chunk; });
  const stopped = new Promise(resolve => {
    child.once("error", error => { log += error.message; resolve(); });
    child.once("close", resolve);
  });
  const origin = "http://127.0.0.1:" + port;
  async function stop() {
    child.kill();
    await stopped;
  }
  for (let attempt = 0; attempt < 75; attempt += 1) {
    const ready = await fetch(origin + "/api/health", {signal: AbortSignal.timeout(300)}).catch(() => null);
    if (ready?.ok) {
      await ready.json();
      return {origin, stop};
    }
    if (child.exitCode !== null || !child.pid) break;
    await delay(80);
  }
  await stop();
  throw new Error("Studio did not start. " + log);
}

async function expectJson(origin, path, status, options) {
  const response = await fetch(origin + path, {signal: AbortSignal.timeout(4000), ...options});
  const payload = await response.json();
  assert.equal(response.status, status, JSON.stringify(payload));
  return payload;
}

function json(body, origin) {
  return {method: "POST", headers: {"Content-Type": "application/json", Origin: origin}, body: JSON.stringify(body)};
}

function media(body) {
  return {method: "POST", headers: {"Content-Type": "application/octet-stream"}, body};
}

test("Film and Game persist independent media and editor histories across a restart", async () => {
  const storage = await mkdtemp(join(tmpdir(), "simplibator-workspaces-"));
  const port = await unusedPort();
  let studio;
  try {
    studio = await startStudio(port, storage);
    const {origin} = studio;
    const api = (path, status, options) => expectJson(origin, path, status, options);
    const startup = await api("/api/projects", 200);
    assert.deepEqual(startup.projects.map(project => [project.kind, project.href]), [["legacy", "/"]]);
    assert.deepEqual(await api("/api/hub", 200), {mode: "local-only", reachable: false, capabilities: null});
    assert.equal((await api("/api/projects", 400, json({name: "Invalid", kind: []}, origin))).code, "invalid_input");
    await api("/api/projects", 403, json({name: "Invalid", kind: "game"}, "https://example.invalid"));

    const film = (await api("/api/projects", 201, json({name: "Місток", kind: "film"}, origin))).project;
    const game = (await api("/api/projects", 201, json({name: "Місток", kind: "game"}, origin))).project;
    assert.notEqual(film.id, game.id);
    assert.deepEqual((await api(film.href + "api/project", 200)).project, film);
    assert.deepEqual(await api(film.href + "api/rigs", 200), {assets: []});
    assert.deepEqual((await api(film.href + "api/animations", 200)).clips, []);

    const assetPath = film.href + "api/project-assets";
    assert.equal((await api(assetPath + "?name=../test.png", 400, media(png))).code, "invalid_filename");
    assert.equal((await api(assetPath + "?name=test.svg", 400, media(png))).code, "unsupported_media");
    assert.equal((await api(assetPath + "?name=test.png", 400, media(Buffer.alloc(24)))).code, "invalid_media");
    const uploadUrl = assetPath + "?name=" + encodeURIComponent("Кадр.png");
    const {asset} = await api(uploadUrl, 201, media(png));
    assert.equal(asset.sourceName, "Кадр.png");
    assert.equal(asset.mime, "image/png");
    assert.equal(asset.mediaType, "image");
    assert.equal(asset.sha256, digest(png));
    assert.equal(asset.size, png.length);
    assert.ok(asset.url.startsWith(film.href + "media/"));
    const exported = await fetch(origin + asset.url);
    assert.equal(exported.headers.get("content-type"), "image/png");
    assert.equal(digest(Buffer.from(await exported.arrayBuffer())), asset.sha256);
    const range = await fetch(origin + asset.url, {headers: {Range: "bytes=0-7"}});
    assert.equal(range.status, 206);
    assert.deepEqual(Buffer.from(await range.arrayBuffer()), png.subarray(0, 8));
    const suffix = asset.url.slice(film.href.length);
    await api(game.href + suffix, 404);
    await api("/" + suffix, 404);
    assert.deepEqual((await api(game.href + "api/project-assets", 200)).assets, []);
    assert.deepEqual((await api("/api/project-assets", 200)).assets, []);

    const edit = json({name: "Початковий кадр", notes: "Перевірено\nКадр 1", expectedRevision: asset.revision}, origin);
    const metadata = "api/project-assets/" + asset.id + "/metadata";
    await api(game.href + metadata, 404, edit);
    const responses = await Promise.all([
      fetch(origin + film.href + metadata, edit),
      fetch(origin + film.href + metadata, edit),
    ]);
    // Both clients use the same revision. Exactly one write can commit.
    responses.sort((a, b) => a.status - b.status);
    assert.deepEqual(responses.map(response => response.status), [200, 409]);
    const {asset: updated} = await responses[0].json();
    assert.equal((await responses[1].json()).code, "revision_conflict");
    assert.equal(updated.notes, "Перевірено\nКадр 1");
    assert.notEqual(updated.revision, asset.revision);
    assert.equal(updated.sha256, asset.sha256);
    assert.equal(updated.url, asset.url);

    const legacyStylePath = game.href + "api/assets";
    const gameAsset = (await api(legacyStylePath, 200, json({stage: 2, name: "Game-only"}, origin))).asset;
    const stage = state => state.stages[1].assets;
    assert.equal(stage(await api(game.href + "api/state", 200))[0].id, gameAsset);
    assert.deepEqual(stage(await api(film.href + "api/state", 200)), []);
    assert.deepEqual(stage(await api("/api/state", 200)), []);

    await studio.stop();
    studio = await startStudio(port, storage);
    assert.equal((await api("/api/projects", 200)).projects.length, 3);
    assert.deepEqual((await api(assetPath, 200)).assets, [updated]);
    assert.equal(stage(await api(game.href + "api/state", 200))[0].id, gameAsset);
    const unchanged = await fetch(origin + updated.url);
    assert.equal(digest(Buffer.from(await unchanged.arrayBuffer())), asset.sha256);
  } finally {
    if (studio) await studio.stop();
    await rm(storage, {recursive: true, force: true});
  }
});


test("A cartoon take uses the exact PNG revision from its own project", async () => {
  const storage = await mkdtemp(join(tmpdir(), "simplibator-first-frame-"));
  const port = await unusedPort();
  let studio;
  try {
    studio = await startStudio(port, storage, videoFixture);
    const {origin} = studio;
    const api = (path, status, options) => expectJson(origin, path, status, options);
    const create = async name => (await api("/api/projects", 201, json({name, kind: "film"}, origin))).project.href;
    const [film, other] = await Promise.all([create("Cartoon"), create("Other film")]);
    const make = async scope => (await api(scope + "api/assets", 200, json({stage: 9, name: "Take"}, origin))).asset;
    const [take, otherTake] = await Promise.all([make(film), make(other)]);
    const {asset: image} = await api(film + "api/project-assets?name=first.png", 201, media(png));
    const {asset: otherImage} = await api(film + "api/project-assets?name=next.png", 201, media(png));
    const {asset: audio} = await api(film + "api/project-assets?name=first.wav", 201,
                                    media(Buffer.from("RIFF\x08\x00\x00\x00WAVEdata")));
    const frame = media => ({asset: media.id, revision: media.revision});
    const body = (asset, firstFrame) => ({asset, expected: null, prompt: "Two quick hops.", action: "video",
                                         video: {preset: "cartoon", firstFrame}});
    const submit = (scope, status, request) => api(scope + "api/versions", status, json(request, origin));
    const original = body(take, frame(image));
    assert.equal((await submit(other, 404, body(otherTake, frame(image)))).code, "asset_not_found");
    assert.equal((await submit(film, 404, body(take, {...frame(image), revision: otherImage.revision}))).code,
                 "asset_not_found");
    assert.equal((await submit(film, 400, body(take, frame(audio)))).code, "video_first_frame");
    assert.equal((await submit(film, 400, body(take, {...frame(image), url: image.url}))).code, "video_first_frame");
    assert.equal((await submit(film, 400, {...original, action: "note"})).code, "video_options");
    assert.equal((await submit(film, 400, {...original, video: {preset: "unrecognized"}})).code, "video_options");
    assert.deepEqual((await api(film + "api/state", 200)).stages[8].assets[0].versions, []);

    const {asset: updated} = await api(film + `api/project-assets/${image.id}/metadata`, 200,
      json({name: "New label", notes: "", expectedRevision: image.revision}, origin));
    assert.notEqual(updated.revision, image.revision);
    const result = await submit(film, 200, original);
    const version = (await api(film + "api/state", 200)).stages[8].assets[0].versions[0];
    assert.equal(version.id, result.version);
    assert.deepEqual(version.meta, {preset: "cartoon", receivedSha256: image.sha256,
                                    firstFrame: {id: image.id, revision: image.revision, sha256: image.sha256}});
    assert.ok((await api(film + "api/film/sources", 200)).sources.some(entry =>
      entry.id === version.id && entry.mediaType === "video" && entry.url === version.preview));
    assert.deepEqual((await api(other + "api/film/sources", 200)).sources, []);
    assert.deepEqual((await api(other + "api/state", 200)).stages[8].assets[0].versions, []);
  } finally {
    if (studio) await studio.stop();
    await rm(storage, {recursive: true, force: true});
  }
});
