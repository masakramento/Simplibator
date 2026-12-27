import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {resolveObjectURL} from "node:buffer";
import {crc32, deflateRawSync} from "node:zlib";
import {test} from "node:test";
import {inspectPackage, mount} from "../web/workflow-package.mjs";

// Synthetic ZIPs only. No filesystem, member extraction, browser upload or server.
function archive(entries, comment = "") {
  const local = [], central = [];
  let pos = 0;
  for (const spec of entries) {
    const name = Buffer.from(spec.name), data = Buffer.from(spec.data ?? "");
    const packed = spec.deflate ? deflateRawSync(data) : data;
    const desc = spec.descriptor ? 8 : 0;
    const flags = (spec.flags ?? 2048) | desc;
    const extra = spec.extra || Buffer.alloc(0);
    const localExtra = spec.localExtra ?? extra;
    const head = Buffer.alloc(30), row = Buffer.alloc(46), trailer = Buffer.alloc(16);
    head.writeUInt32LE(0x04034b50);
    head.writeUInt16LE(20, 4);
    head.writeUInt16LE(flags, 6);
    head.writeUInt16LE(spec.deflate ? 8 : 0, 8);
    head.writeUInt16LE(name.length, 26);
    head.writeUInt16LE(localExtra.length, 28);
    row.writeUInt32LE(0x02014b50);
    row.writeUInt16LE(0x0314, 4);
    head.copy(row, 6, 4, 14);
    trailer.writeUInt32LE(0x08074b50);
    trailer.writeUInt32LE(crc32(data), 4);
    trailer.writeUInt32LE(packed.length, 8);
    trailer.writeUInt32LE(spec.declared ?? data.length, 12);
    if (!desc) trailer.copy(head, 14, 4);
    trailer.copy(row, 16, 4);
    row.writeUInt16LE(name.length, 28);
    row.writeUInt16LE(extra.length, 30);
    row.writeUInt32LE(spec.attrs || 0, 38);
    row.writeUInt32LE(pos, 42);
    const part = Buffer.concat([head, name, localExtra, packed, ...(desc ? [trailer] : [])]);
    local.push(part);
    pos += part.length;
    central.push(row, name, extra);
  }
  const index = Buffer.concat(central), end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50);
  end.writeUInt16LE(entries.length, 8);
  end.writeUInt16LE(entries.length, 10);
  end.writeUInt32LE(index.length, 12);
  end.writeUInt32LE(pos, 16);
  end.writeUInt16LE(Buffer.byteLength(comment), 20);
  return Buffer.concat([...local, index, end, Buffer.from(comment)]);
}

const inspect = raw => inspectPackage(new Blob([raw]));
const inspectApk = raw => inspectPackage(new File([raw], "user-selected.APK"));
const manifest = {name:"AndroidManifest.xml", data:"fake manifest"};

// The fake metadata has opaque bytes and no signature. No keys or signing tools.
function withApkMetadata(raw, align = true) {
  const end = Buffer.from(raw.subarray(-22)), at = end.readUInt32LE(16);
  const padding = Buffer.alloc(align ? (4096 - at % 4096) % 4096 : 0);
  const metadata = Buffer.alloc(64, 37);
  metadata.writeBigUInt64LE(56n);
  metadata.writeBigUInt64LE(56n, 40);
  metadata.write("APK Sig Block 42", 48);
  end.writeUInt32LE(at + padding.length + metadata.length, 16);
  return Buffer.concat([raw.subarray(0,at), padding, metadata, raw.subarray(at,-22), end]);
}

const sha = data => createHash("sha256").update(data).digest("hex");
const sample = archive([
  {name:"My build/"}, {name:"My build/Game.exe", data:"fake binary"},
  {name:"My build/Рівень.pak", data:"a".repeat(8192), deflate:true, descriptor:true},
  {name:"My build/Sound.ogg", data:"sample"}, {name:"My build/audio.WAV", data:"sample2"},
  {name:"My build/run.js", data:"throw Error('must never execute')"},
], "Sample comment PK\u0005\u0006");

test("reads only ZIP metadata and raw bytes, aggregates by type, leaves entry names out of the passport", async () => {
  const result = await inspect(sample);
  assert.deepEqual(result.issues, {});
  assert.equal(result.archiveBytes, sample.length);
  assert.equal(result.files, 5);
  assert.equal(result.directories, 1);
  assert.equal(result.groups.binary.files, 1);
  assert.equal(result.groups.assets.declaredBytes, 8192);
  assert.ok(result.groups.assets.compressedBytes < 8192);
  assert.equal(result.groups.audio.files, 2);
  assert.equal(result.groups.scripts.files, 1);
  assert.equal(result.sha256, sha(sample));
  assert.doesNotMatch(JSON.stringify(result), /My build|Рівень|Game\.exe|must never execute/);
});

test("bounded reads match Node SHA-256 across block, padding and header boundaries", async () => {
  for (const end of [0,1,29,55,56,63,64,65]) {
    const total = 1024 ** 2 + end + 128;
    const rows = [{name:"a", data:Buffer.alloc(1024 ** 2 - 49, 37)}, {name:"second"}];
    const raw = archive(rows, "x".repeat(total + 256 - archive(rows).length));
    assert.equal(raw.length % 64, end % 64);
    const archiveBlob = new Blob([raw]);
    let progress = 0;
    const result = await inspectPackage({
      size: raw.length,
      slice(a,b) { assert.ok(b-a <= 1024 ** 2); return archiveBlob.slice(a,b); },
    }, {progress(p) {assert.ok(p > progress); progress = p;}});
    assert.equal(result.sha256, sha(raw));
    assert.equal(progress, 1);
    assert.deepEqual(result.issues, {});
  }
});

test("reports problematic entries by one-based index, including file and directory aliases", async () => {
  const names = ["../a", "C:/bad", "bad\\file", "CON.txt", "/etc/missing", "a//b", "bad. ", "foo\u202ex",
    "same.bin", "SAME.BIN", "nested/file", "nested", "cfg/.env", "é", "e\u0301"];
  const result = await inspect(archive([
    ...names.map(name => ({name})), {name:"link",attrs:0xa1ff0000}, {name:"secret",flags:1},
    {name:"name.txt",extra:Buffer.from([0x75,0x70,0,0])},
    {name:"bomb",deflate:true,data:"x",declared:1000000000},
    {name:Buffer.from([0xff])},
  ]));
  assert.deepEqual(result.issues.path, [1,2,3,4,5,6,7,8]);
  assert.deepEqual(result.issues.collision.sort((a,b) => a-b), [10,11,15]);
  assert.deepEqual(result.issues.private, [13]);
  assert.deepEqual(result.issues.link, [16]);
  assert.deepEqual(result.issues.encrypted, [17]);
  assert.deepEqual(result.issues.alternateName, [18]);
  assert.deepEqual(result.issues.ratio, [19]);
  assert.deepEqual(result.issues.encoding, [20]);
  assert.doesNotMatch(JSON.stringify(result), /etc|SAME|CON\.txt|nested|secret/);
});

test("checks central and local headers, including optional data descriptors", async () => {
  for (const where of ["name", "flags", "length", "descriptor"]) {
    const raw = archive([{name:"a.txt",data:"test",descriptor:where === "descriptor"}]);
    const pos = {name:30, flags:6, length:22, descriptor:46}[where];
    raw[pos] ^= 1;
    assert.deepEqual((await inspect(raw)).issues.different, [1]);
  }
  assert.deepEqual((await inspect(archive([]))).issues, {empty:[]});
});

test("APK recognizes a manifest, ARM64 libraries and the Unreal payload by exact paths only", async () => {
  const raw = withApkMetadata(archive([
    {...manifest, localExtra:Buffer.alloc(3)},
    {name:"classes.dex",data:"fake dex"},
    {name:"lib/arm64-v8a/libUnreal.so", data:"one"},
    {name:"lib/arm64-v8a/libOther.so", data:"two"},
    {name:"lib/x86_64/libOther.so", data:"three"},
    {name:"assets/lib/arm64-v8a/libOther.so",data:"four"},
    {name:"assets/main.obb.png",data:"game data",descriptor:true},
  ]));
  const report = await inspectApk(raw);
  assert.equal(report.schema, "studio-game-apk-v1");
  assert.deepEqual(report.issues, {});
  assert.deepEqual(report.apk, {manifest:true, arm64Libraries:2, epicArm64:false, unrealMainBytes:9, signingBlockBytes:64});
  assert.equal(report.groups.assets.declaredBytes, 9);
  assert.equal(report.groups.binary.files, 5);
  assert.equal(report.sha256, sha(raw));
  assert.match(report.inspection, /Signatures and installability unverified/);
  assert.doesNotMatch(JSON.stringify(report), /user-selected|libUnreal|fake manifest|\.obb\.png/);
});

test("Epic ARM64 requires the expected native library in the correct ABI directory", async () => {
  const native = {name:"lib/arm64-v8a/libEOSSDK.so",data:"sample"};
  const result = await inspectApk(archive([manifest, native]));
  assert.equal(result.apk.epicArm64, true);
  assert.doesNotMatch(JSON.stringify(result), /libEOSSDK/);
  for (const other of [{data:""}, {name:"assets/"+native.name}, {name:"lib/x86_64/libEOSSDK.so"},
    {name:"lib/arm64-v8a/libeossdk.so"}, {attrs:0xa1ff0000}, {flags:1}]) {
    const report = await inspectApk(archive([manifest, {...native,...other}]));
    assert.equal(report.apk.epicArm64, false);
  }
});

test("ordinary APKs need a nonempty root manifest and no specific CPU, signing block or engine", async () => {
  const raw = archive([{...manifest, localExtra:Buffer.from([0x35,0xd9,3,0,4,0,0])}]);
  const report = await inspectApk(raw);
  assert.deepEqual(report.issues, {});
  assert.deepEqual(report.apk, {manifest:true, arm64Libraries:0, epicArm64:false, unrealMainBytes:0, signingBlockBytes:0});
  for (const entries of [[], [{name:manifest.name}], [{...manifest,name:"nested/AndroidManifest.xml"}],
    [{...manifest,name:"androidmanifest.xml"}], [{...manifest,attrs:0xa1ff0000}]]) {
    const result = await inspectApk(archive(entries));
    assert.deepEqual(result.issues.manifest, []);
    assert.equal(result.apk.manifest, false);
  }
  const zip = await inspect(raw);
  assert.equal(zip.schema, "studio-game-zip-v1");
  assert.equal(zip.apk, undefined);
});

test("alignment and opaque metadata exceptions stay local to APKs and bounded by real entry offsets", async () => {
  const padded = archive([{...manifest,localExtra:Buffer.alloc(3)}]);
  await assert.rejects(inspect(padded), /malformed/);
  const lib = "lib/arm64-v8a/libGame.so";
  const pagePad = Buffer.alloc(16384 - 30 - Buffer.byteLength(lib));
  const pageAligned = archive([{name:lib,localExtra:pagePad,data:"test"},manifest]);
  assert.deepEqual((await inspectApk(pageAligned)).issues, {});
  const inside = await inspectApk(archive([manifest,{name:"classes.dex",data:withApkMetadata(archive([manifest]))}]));
  assert.equal(inside.apk.signingBlockBytes,0);
  assert.deepEqual(inside.issues,{});
  for (const localExtra of [Buffer.alloc(2), Buffer.from([0,0,1])]) {
    await assert.rejects(inspectApk(archive([{...manifest,localExtra}])), /malformed/);
  }
  await assert.rejects(inspectApk(archive([{...manifest,extra:Buffer.alloc(3)}])), /malformed/);
  await assert.rejects(inspectApk(archive([{...manifest,localExtra:Buffer.from([1,0,0,0])}])), /limits/);
  for (const descriptor of [false,true]) {
    const base = archive([{...manifest,descriptor}]);
    const at = base.readUInt32LE(base.length - 6);
    const raw = withApkMetadata(base);
    assert.deepEqual((await inspectApk(raw)).issues, {});
    assert.deepEqual((await inspectApk(withApkMetadata(base,false))).issues, {});
    assert.deepEqual((await inspect(raw)).issues.different, [1]);
    for (const index of [at,4096,4096+40,4096+45,4096+55,...(descriptor ? [at-8] : [])]) {
      const bad = Buffer.from(raw);
      bad[index] ^= 1;
      assert.deepEqual((await inspectApk(bad)).issues.different,[1]);
    }
  }
  const flagged = await inspectApk(withApkMetadata(archive([
    manifest,{name:"../bad"},{name:"lib/arm64-v8a/fake.so",attrs:0xa1ff0000},{name:"secret",flags:1},
    {name:"same"},{name:"SAME"},{name:"assets/main.obb.png",data:"x",deflate:true,declared:1000000000},
  ])));
  assert.deepEqual(flagged.issues,{path:[2],link:[3],encrypted:[4],collision:[6],ratio:[7]});
});

test("rejects malformed, truncated, overlapping, multi-volume and out-of-scope archives", async () => {
  await assert.rejects(inspect(Buffer.from("not a ZIP")), /malformed/);
  await assert.rejects(inspect(sample.subarray(0,-1)), /malformed/);
  await assert.rejects(inspectPackage({size:2**32}), /limits/);
  for (const kind of ["disk","count","offset","local","central","overlap"]) {
    const raw = archive([{name:"x"},{name:"b"}]);
    const end = raw.length - 22;
    const index = raw.readUInt32LE(end+16);
    if (kind === "disk") raw.writeUInt16LE(1,end+4);
    if (kind === "count") raw.writeUInt32LE(0xffffffff,end+8);
    if (kind === "offset") raw.writeUInt32LE(0xffffffff,end+16);
    if (kind === "local") raw[0] = 0;
    if (kind === "central") raw[index] = 0;
    if (kind === "overlap") raw.writeUInt32LE(3,index+47+42);
    await assert.rejects(inspect(raw), /limits|malformed/);
  }
  await assert.rejects(inspect(archive([{name:"a", extra:Buffer.from([1,0,0,0])}])), /limits/);
  await assert.rejects(inspect(archive([{name:"a", extra:Buffer.from([2,0,1,0])}])), /malformed/);
});

test("a caller can stop hashing without accepting a partial digest", async () => {
  const active = new AbortController();
  const archiveBlob = new Blob([archive([{name:"many",data:Buffer.alloc(2**21)}])]);
  await assert.rejects(inspectPackage(archiveBlob, {
    signal:active.signal, progress() {active.abort();},
  }), /cancelled/);
});

class Element {
  constructor(tag) { this.tag = tag; }
  children = [];
  style = {};
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  setAttribute(name,value) { this[name] = value; }
  all(tag) { return this.children.flatMap(n => [...(n.tag===tag ? [n] : []),...n.all(tag)]); }
  remove() { this.removed = true; }
  click() { this.onclick?.(); }
}

for (const uk of [false,true]) test("local selection, report download, stale result cleanup " + (uk?"UK":"EN"), async t => {
  let link;
  const root = new Element("div");
  globalThis.document = {createElement: tag => tag === "a" ? (link = new Element(tag)) : new Element(tag)};
  t.after(() => delete globalThis.document);
  const network = t.mock.method(globalThis, "fetch", () => { throw Error("Unexpected request"); });
  const clean = mount(root,uk);
  const [input] = root.all("input"), [picker,clear] = root.all("button");
  assert.match(picker.textContent, uk ? /Вибрати ZIP/ : /Select game ZIP/);
  assert.match(picker.textContent, /APK/);
  assert.ok(input.accept.split(",").includes(".apk"));
  input.files = [new File([sample], "private-local-name.zip")];
  await input.onchange();
  assert.equal(root.all("code")[0].textContent, sha(sample));
  root.all("button").at(-1).click();
  assert.match(link.download, /^studio-game-[a-f0-9]{12}\.json$/);
  const metadata = await resolveObjectURL(link.href).text();
  assert.equal(JSON.parse(metadata).sha256, sha(sample));
  assert.doesNotMatch(metadata, /private-local-name/);
  clear.click();
  assert.equal(root.all("code").length, 0);
  const pending = input.onchange();
  clear.click();
  await pending;
  assert.equal(root.all("code").length, 0);
  input.files = [new File(["bad"], "private-local-name.zip")];
  await input.onchange();
  assert.ok(root.all("p").some(el => el.textContent.includes(uk?"структуру ZIP":"ZIP structure")));
  input.files = [new File([withApkMetadata(archive([manifest]))], "local-app.apk")];
  await input.onchange();
  assert.ok(root.all("p").some(el => el.textContent.includes(uk?"не перевіряє підписи":"does not verify signatures")));
  assert.ok(root.all("span").some(el => el.textContent === (uk?"Бібліотеки ARM64":"ARM64 libraries")));
  root.all("button").at(-1).click();
  const apkJSON = await resolveObjectURL(link.href).text();
  assert.equal(JSON.parse(apkJSON).apk.manifest, true);
  assert.doesNotMatch(apkJSON, /local-app|AndroidManifest\.xml/);
  input.files = [new File([archive([{name:"classes.dex"}])], "no-manifest.apk")];
  await input.onchange();
  assert.ok(root.all("p").some(el => el.textContent.includes(uk?"маніфесту Android":"Android manifest entry")));
  assert.equal(network.mock.callCount(), 0);
  clean();
  assert.ok(root.children[0].removed);
});
