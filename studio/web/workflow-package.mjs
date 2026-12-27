// Read only the ZIP index and header metadata, plus raw archive bytes for SHA-256.
// No member decoding, archive paths in the report, uploads or executable entry points.
const block = 1024 * 1024;
const maxEntries = 30000;
const maxIndex = 16 * block;
const utf8 = new TextDecoder("utf-8", {fatal: true, ignoreBOM: true});
const view = data => new DataView(data.buffer, data.byteOffset, data.byteLength);
const u16 = (v, i) => v.getUint16(i, true);
const u32 = (v, i) => v.getUint32(i, true);
function requireZip(ok, code = "malformed") {
  if (!ok) throw new Error(code);
}

async function read(file, offset, length) {
  requireZip(offset >= 0 && length >= 0 && offset + length <= file.size);
  const bytes = new Uint8Array(await file.slice(offset, offset + length).arrayBuffer());
  requireZip(bytes.length === length);
  return bytes;
}

// FIPS 180-4, SHA-256. WebCrypto's one-shot digest would need a contiguous
// copy of the complete game. Each update here is an integral number of blocks.
const rounds = new Uint32Array([
  0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
  0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
  0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
  0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
  0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
  0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
  0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,
  0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2,
]);
const rotate = (n, k) => (n >>> k) | (n << (32 - k));
function sha256() {
  const state = new Uint32Array([0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,
    0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19]);
  const w = new Uint32Array(64);
  function update(data) {
    const input = view(data);
    for (let j = 0; j < data.length; j += 64) {
      for (let i = 0; i < 16; ++i) w[i] = input.getUint32(j + 4*i);
      for (let i = 16; i < 64; ++i) {
        const x = w[i-15], y = w[i-2];
        w[i] = w[i-16] + (rotate(x,7) ^ rotate(x,18) ^ (x >>> 3)) + w[i-7]
             + (rotate(y,17) ^ rotate(y,19) ^ (y >>> 10));
      }
      let a = state[0], b = state[1], c = state[2], d = state[3];
      let e = state[4], f = state[5], g = state[6], h = state[7];
      for (let i = 0; i < 64; ++i) {
        const t = h + (rotate(e,6) ^ rotate(e,11) ^ rotate(e,25)) + ((e & f) ^ (~e & g)) + rounds[i] + w[i];
        const u = (rotate(a,2) ^ rotate(a,13) ^ rotate(a,22)) + ((a & b) ^ (a & c) ^ (b & c));
        h = g; g = f; f = e; e = (d + t) | 0;
        d = c; c = b; b = a; a = (t + u) | 0;
      }
      state[0] += a; state[1] += b; state[2] += c; state[3] += d;
      state[4] += e; state[5] += f; state[6] += g; state[7] += h;
    }
  }
  return {
    add(chunk, last, size) {
      if (!last) return update(chunk);
      const padded = new Uint8Array(Math.ceil((chunk.length + 9) / 64) * 64);
      padded.set(chunk);
      padded[chunk.length] = 128;
      view(padded).setBigUint64(padded.length - 8, BigInt(size) * 8n);
      update(padded);
      return Array.from(state, n => n.toString(16).padStart(8, "0")).join("");
    },
  };
}

async function zipDirectory(file) {
  requireZip(file.size >= 22);
  requireZip(file.size < 0xffffffff, "limits");
  const tail = await read(file, Math.max(0, file.size - 65557), Math.min(65557, file.size));
  const end = view(tail);
  let e = tail.length - 22;
  while (e >= 0 && (u32(end, e) !== 0x06054b50 || e + 22 + u16(end,e+20) !== tail.length)) --e;
  requireZip(e >= 0);
  const count = u16(end,e+10), length = u32(end,e+12), offset = u32(end,e+16);
  requireZip(!u32(end,e+4) && u16(end,e+8) === count && count <= maxEntries
    && length <= maxIndex && offset < 0xffffffff, "limits");
  requireZip(offset + length === file.size - tail.length + e && count * 46 <= length);
  const data = await read(file, offset, length);
  const dir = view(data), entries = [];
  let i = 0;
  while (i < data.length) {
    requireZip(i + 46 <= data.length && u32(dir, i) === 0x02014b50 && entries.length < count);
    const flags = u16(dir,i+8), method = u16(dir,i+10), crc = u32(dir,i+16);
    const compressed = u32(dir,i+20), bytes = u32(dir,i+24), at = u32(dir,i+42);
    const nameSize = u16(dir,i+28), extraSize = u16(dir,i+30), commentSize = u16(dir,i+32);
    requireZip(!u16(dir,i+34) && Math.max(compressed, bytes, at) < 0xffffffff && nameSize <= 1024, "limits");
    const start = i + 46, extra = start + nameSize;
    requireZip(nameSize && extra + extraSize + commentSize <= length && at + 30 + nameSize + compressed <= offset);
    entries.push({index: entries.length + 1, flags, method, crc, bytes, compressed, at, attrs: u32(dir,i+38),
      raw: data.subarray(start, extra), extra: data.subarray(extra, extra + extraSize)});
    i = extra + extraSize + commentSize;
  }
  requireZip(entries.length === count);
  entries.sort((a,b) => a.at - b.at);
  requireZip((entries[0]?.at ?? offset) === 0);
  return {entries, offset};
}

// A signed APK can put an opaque block immediately before the ZIP index.
// Recognize its outer framing only. Do not interpret or validate signatures.
const apkMagic = new TextEncoder().encode("APK Sig Block 42");
async function apkBoundary(file, dataEnd, offset, descriptor, apk) {
  const available = offset - dataEnd;
  if (available < 32) return offset;
  const footer = await read(file, offset - 24, 24);
  if (!apkMagic.every((byte, i) => footer[8 + i] === byte)) return offset;
  const size = view(footer).getBigUint64(0, true);
  if (size < 24n || size + 8n > BigInt(available)) return offset;
  const start = offset - Number(size) - 8;
  if (view(await read(file, start, 8)).getBigUint64(0, true) !== size) return offset;
  apk.signingBlockBytes = offset - start;

  // Android may align the block to 4 KiB with zeros after the final entry.
  // Leave the descriptor intact for the same checks as a regular ZIP.
  if (start % 4096 || start === dataEnd || start - dataEnd >= 4096 + 16) return start;
  const gap = await read(file, dataEnd, start - dataEnd);
  let length = 0;
  if (descriptor) length = gap.length >= 16 && u32(view(gap), 0) === 0x08074b50 ? 16 : 12;
  const padding = gap.length - length;
  return padding > 0 && padding < 4096 && gap.subarray(length).every(b => b === 0)
    ? dataEnd + length : start;
}

function checkExtra(data, warn, alignedApk = false) {
  const v = view(data);
  for (let i = 0; i < data.length;) {
    // Older zipalign can leave up to three trailing zeros after full fields.
    if (alignedApk && i + 4 > data.length && data.subarray(i).every(b => b === 0)) return;
    requireZip(i + 4 <= data.length);
    const id = u16(v,i);
    requireZip(id !== 1, "limits");
    if (id === 0x7075) warn("alternateName");
    i += 4 + u16(v,i+2);
    requireZip(i <= data.length);
  }
}

function inspectName(row, warn, seen) {
  let name;
  try { name = utf8.decode(row.raw); }
  catch { warn("encoding"); return {path: "", leaf: ""}; }
  if (!(row.flags & 2048) && /[^\x00-\x7f]/.test(name)) warn("encoding");
  const parts = name.normalize("NFC").replaceAll("\\", "/").replace(/\/$/, "").toLowerCase().split("/");
  requireZip(parts.length <= 64, "limits");
  if (name.includes("\\") || parts.some(p => !p || p === "." || p === ".." ||
      /[\x00-\x1f\x7f<>:"|?*\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]|[ .]$/.test(p) ||
      /^(?:con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³]) *(?:\.|$)/.test(p))) warn("path");
  if (parts.some(p => [".git", ".env", ".ssh"].includes(p) || p.startsWith(".env."))) warn("private");
  const canonical = parts.join("/");
  if (seen.has(canonical)) warn("collision");
  if (!seen.has(canonical) || !row.folder) seen.set(canonical, row);
  return {path: name, leaf: parts.at(-1)};
}

function apkGroup(apk, path, row, warnings) {
  const declared = row.bytes && row.compressed && !warnings.has("link") && !warnings.has("different");
  if (declared && path === "AndroidManifest.xml") apk.manifest = true;
  if (declared && /^lib\/arm64-v8a\/[^/]+\.so$/.test(path)) ++apk.arm64Libraries;
  if (declared && !warnings.size && path === "lib/arm64-v8a/libEOSSDK.so") apk.epicArm64 = true;
  if (path === "assets/main.obb.png") {
    if (declared) apk.unrealMainBytes = row.bytes;
    return "assets";
  }
  if (/^classes\d*\.dex$/.test(path)) return "binary";
}

function group(name) {
  if (/\.(exe|dll|so|dylib|appimage|bin|wasm)$/.test(name)) return "binary";
  if (/\.(ps1|py|vbs|js|mjs|sh|bat|cmd|lua|gd)$/.test(name)) return "scripts";
  if (/\.(wav|ogg|mp3|flac|m4a|opus|aac)$/.test(name)) return "audio";
  if (/\.(png|jpe?g|bmp|dds|webp|svg|tga|gif|webm|mp4|mov)$/.test(name)) return "visuals";
  if (/\.(pak|ucas|utoc|pck|uasset|bundle|data|assets|unity3d|glb|gltf)$/.test(name)) return "assets";
  if (/\.(ini|json|cfg|txt|xml|md|html|yaml|toml)$/.test(name)) return "config";
  return "other";
}

export async function inspectPackage(file, {progress = () => {}, signal} = {}) {
  const {entries, offset} = await zipDirectory(file);
  const report = {schema: "studio-game-zip-v1", sha256: "", archiveBytes: file.size, files: 0, directories: 0,
    declaredBytes: 0, compressedBytes: 0, groups: {}, issues: {}, inspection: "ZIP32 headers only, no extraction or CRC verification"};
  if (/\.apk$/i.test(file.name)) {
    report.schema = "studio-game-apk-v1";
    report.apk = {manifest: false, arm64Libraries: 0, epicArm64: false, unrealMainBytes: 0, signingBlockBytes: 0};
    report.inspection += ". APK entries by name and declared size only. Signatures and installability unverified.";
  }
  const seen = new Map(), hash = sha256();
  let next = 0;
  for (let start = 0; start < file.size; start += block) {
    if (signal?.aborted) throw new Error("cancelled");
    const chunk = await read(file, start, Math.min(block, file.size - start));
    const end = start + chunk.length;
    while (next < entries.length && entries[next].at < end) {
      const row = entries[next++];
      const warnings = new Set();
      const warn = k => warnings.add(k);
      let boundary = entries[next]?.at ?? offset;
      requireZip(row.at >= start && row.at + 30 <= boundary);
      const head = view(row.at + 30 <= end ? chunk.subarray(row.at - start) : await read(file, row.at, 30));
      requireZip(u32(head,0) === 0x04034b50);
      const nameSize = u16(head,26), extraSize = u16(head,28);
      const from = row.at + 30, stop = from + nameSize + extraSize;
      requireZip(nameSize <= 1024 && stop + row.compressed <= boundary);
      if (report.apk && next === entries.length) {
        boundary = await apkBoundary(file, stop + row.compressed, offset, row.flags & 8, report.apk);
      }
      const meta = stop <= end ? chunk.subarray(from - start, stop - start) : await read(file, from, stop - from);
      if (row.flags !== u16(head,6) || row.method !== u16(head,8) || nameSize !== row.raw.length ||
          !row.raw.every((b,i) => meta[i] === b)) warn("different");
      if (!(row.flags & 8) && (u32(head,14) !== row.crc || u32(head,18) !== row.compressed ||
          u32(head,22) !== row.bytes || stop + row.compressed !== boundary)) warn("different");
      if (row.flags & 8) {
        const fromData = stop + row.compressed, length = boundary - fromData;
        if (![12,16].includes(length)) warn("different");
        else {
          const desc = view(boundary <= end ? chunk.subarray(fromData - start) : await read(file, fromData, length));
          const i = length - 12;
          if ((i && u32(desc,0) !== 0x08074b50) || u32(desc,i) !== row.crc ||
              u32(desc,i+4) !== row.compressed || u32(desc,i+8) !== row.bytes) warn("different");
        }
      }
      checkExtra(row.extra, warn);
      checkExtra(meta.subarray(nameSize), warn, report.apk && !row.method && stop % 4 === 0);
      const unix = (row.attrs >>> 16) & 0xf000;
      if ((unix && ![0x4000, 0x8000].includes(unix)) || (row.attrs & 0x400)) warn("link");
      if (row.flags & 0x2041) warn("encrypted");
      if (![0,8].includes(row.method)) warn("method");
      row.folder = row.raw.at(-1) === 47;
      const {path, leaf} = inspectName(row, warn, seen);
      if ((row.folder && row.bytes) || (!row.folder && (unix === 0x4000 || (row.attrs & 16))) ||
          (!row.method && row.compressed !== row.bytes)) warn("different");
      if (row.bytes > 32 * block && row.bytes > 500 * row.compressed) warn("ratio");
      report.declaredBytes += row.bytes;
      report.compressedBytes += row.compressed;
      if (row.folder) report.directories++;
      else {
        report.files++;
        const type = (report.apk && apkGroup(report.apk, path, row, warnings)) || group(leaf);
        const g = report.groups[type] ??= {files: 0, declaredBytes: 0, compressedBytes: 0};
        ++g.files;
        g.declaredBytes += row.bytes;
        g.compressedBytes += row.compressed;
      }
      for (const issue of warnings) (report.issues[issue] ??= []).push(row.index);
    }
    const result = hash.add(chunk, end === file.size, file.size);
    if (result) report.sha256 = result;
    progress(end / file.size);
  }
  const conflicts = new Set(report.issues.collision);
  for (const [path, row] of seen) {
    for (let i = path.indexOf("/"); i >= 0; i = path.indexOf("/", i + 1)) {
      const parent = seen.get(path.slice(0,i));
      if (parent && !parent.folder) conflicts.add(row.index);
    }
  }
  if (conflicts.size) report.issues.collision = [...conflicts];
  if (signal?.aborted) throw new Error("cancelled");
  if (!report.files) report.issues.empty = [];
  if (report.apk && !report.apk.manifest) report.issues.manifest = [];
  return report;
}

const words = {
  intro: ["Choose a game ZIP or Android APK to check on this device. Nothing is uploaded, extracted or run.",
    "Вибери ZIP гри або APK для Android на цьому пристрої. Studio не надсилає, не розпаковує й не запускає файли."],
  picker: ["Select game ZIP or APK", "Вибрати ZIP або APK гри"],
  clear: ["Clear", "Очистити"],
  stop: ["Cancel", "Скасувати"],
  checking: ["Checking headers and computing SHA-256", "Перевіряємо заголовки та обчислюємо SHA-256"],
  title: ["Build report", "Паспорт збірки"],
  ready: ["No issues found in the checked headers.", "У перевірених заголовках проблем не виявлено."],
  review: ["Review these issues before sharing the build.", "Перед передачею збірки перевір ці зауваження."],
  limits: ["Use a single ZIP32 below 4 GiB with up to 30,000 entries, a 16 MiB index and short paths. ZIP64 is unsupported.",
    "Вибери однотомний ZIP32 до 4 ГіБ із щонайбільше 30 000 записів, індексом до 16 МіБ і короткими шляхами. ZIP64 не підтримується."],
  malformed: ["Cannot read the ZIP structure. Choose a complete ZIP or APK file.",
    "Не вдалося прочитати структуру ZIP. Вибери повний файл ZIP або APK."],
  failed: ["Cannot read this file. Select it again.", "Не вдалося прочитати файл. Вибери його ще раз."],
  files: ["Files", "Файли"],
  folders: ["Folders", "Папки"],
  archive: ["ZIP size", "Розмір ZIP"],
  apkSize: ["APK size", "Розмір APK"],
  apkManifest: ["Android manifest", "Маніфест Android"],
  arm64: ["ARM64 libraries", "Бібліотеки ARM64"],
  epic: ["Epic Online Services library (ARM64)", "Бібліотека Epic Online Services (ARM64)"],
  epicNote: ["An SDK entry alone cannot confirm sign-in, lobby discovery or gameplay.",
    "Для перевірки входу, пошуку кімнат і гри через Epic потрібен мережевий тест."],
  unreal: ["Embedded Unreal game data", "Вбудовані дані гри Unreal"],
  metadata: ["APK signing block size", "Розмір блоку підпису APK"],
  listed: ["Listed", "Є в індексі"],
  missing: ["Not found", "Не знайдено"],
  manifest: ["Missing, empty or inconsistent Android manifest entry", "Запис маніфесту Android відсутній, порожній або неузгоджений"],
  apkScope: ["Android entries are identified by their names and declared sizes. Studio does not verify signatures, installation or device support.",
    "Записи Android визначено за назвами та заявленими розмірами. Studio не перевіряє підписи, встановлення чи сумісність із пристроєм."],
  declared: ["Declared unpacked size", "Заявлений розмір після розпакування"],
  contents: ["Contents by declared size", "Склад за заявленим розміром"],
  binary: ["Executables and libraries", "Програми та бібліотеки"],
  audio: ["Audio", "Аудіо"],
  scripts: ["Scripts", "Скрипти"],
  visuals: ["Images and videos", "Зображення та відео"],
  assets: ["Game assets", "Ресурси гри"],
  config: ["Settings and text", "Налаштування й тексти"],
  other: ["Other files", "Інші файли"],
  empty: ["No files", "Немає файлів"],
  path: ["Unsafe or non-portable paths", "Небезпечні або несумісні шляхи"],
  collision: ["Conflicting file or folder names", "Конфлікт назв файлів або папок"],
  private: ["Possible private settings", "Можливі приватні налаштування"],
  encoding: ["Unverified filename encoding", "Непідтверджене кодування назв"],
  alternateName: ["Alternate names in ZIP metadata", "Альтернативні назви в метаданих ZIP"],
  encrypted: ["Encrypted entries", "Зашифровані записи"],
  link: ["Links or special files", "Посилання або спеціальні файли"],
  method: ["Uncommon compression method", "Нетиповий метод стиснення"],
  ratio: ["Very high compression ratio", "Дуже високий коефіцієнт стиснення"],
  different: ["Inconsistent ZIP headers or sizes", "Неузгоджені заголовки або розміри ZIP"],
  issueGuide: ["Numbers refer to entries in ZIP index order.", "Номери відповідають порядку записів в індексі ZIP."],
  scope: ["SHA-256 covers the entire archive. This checks headers only. Contents, CRCs, game compatibility and safety remain unverified.",
    "SHA-256 охоплює весь архів. Перевірено лише заголовки. Вміст, CRC, сумісність і безпечність гри потребують окремої перевірки."],
  save: ["Download JSON report", "Завантажити звіт JSON"],
  privacy: ["The report omits paths and filenames.", "У звіті немає шляхів і назв файлів."],
};

export function mount(root, uk) {
  const t = key => words[key][uk ? 1 : 0];
  const number = new Intl.NumberFormat(uk ? "uk" : "en", {maximumFractionDigits: 2});
  const fmt = n => number.format(n);
  function size(bytes) {
    const power = bytes ? Math.min(4, Math.floor(Math.log(bytes) / Math.log(1024))) : 0;
    return fmt(bytes / 1024 ** power) + " " + ["B", "KiB", "MiB", "GiB", "TiB"][power];
  }
  function el(tag, label = "", cls = "") {
    const node = document.createElement(tag);
    node.textContent = label;
    node.className = cls;
    return node;
  }
  const panel = el("section", "", "wf-stack");
  const controls = el("div", "", "wf-row");
  const input = el("input");
  input.type = "file";
  input.accept = ".zip,.apk,application/zip,application/vnd.android.package-archive";
  input.hidden = true;
  const choose = el("button", t("picker"), "action action-primary");
  const clear = el("button", t("clear"), "action action-secondary");
  choose.type = clear.type = "button";
  choose.onclick = () => input.click();
  const status = el("p", "", "wf-note");
  status.setAttribute("role", "status");
  const bar = el("progress");
  bar.max = 1;
  bar.setAttribute("aria-label", t("checking"));
  const body = el("div", "", "wf-stack wf-divider");
  let job = null, disposed = false;
  function reset() {
    job?.abort();
    job = null;
    input.value = "";
    clear.hidden = bar.hidden = status.hidden = body.hidden = true;
    choose.disabled = false;
    body.replaceChildren();
    status.textContent = "";
  }
  function present(report) {
    const issues = Object.entries(report.issues);
    const summary = el("div", "", "wf-stats");
    const apk = report.apk;
    const stats = [["files", fmt(report.files)], ["folders", fmt(report.directories)],
      [apk ? "apkSize" : "archive", size(report.archiveBytes)], ["declared", size(report.declaredBytes)]];
    if (apk) stats.push(["apkManifest", t(apk.manifest ? "listed" : "missing")], ["arm64", fmt(apk.arm64Libraries)],
      ["unreal", apk.unrealMainBytes ? size(apk.unrealMainBytes) : t("missing")],
      ["metadata", apk.signingBlockBytes ? size(apk.signingBlockBytes) : t("missing")]);
    if (apk?.unrealMainBytes || apk?.epicArm64) stats.push(["epic", t(apk.epicArm64 ? "listed" : "missing")]);
    for (const [label, value] of stats) {
      const cell = el("div", "", "wf-stat");
      cell.append(el("strong", value), el("span", t(label)));
      summary.append(cell);
    }
    const digest = el("code", report.sha256);
    const groups = el("div");
    groups.append(el("h3", t("contents")));
    const sorted = Object.entries(report.groups).sort((a,b) => b[1].declaredBytes - a[1].declaredBytes);
    for (const [key,g] of sorted) {
      const row = el("div", "", "wf-row wf-between");
      row.append(el("span", t(key) + " · " + fmt(g.files)), el("strong", size(g.declaredBytes)));
      groups.append(row);
    }
    const warnings = el("div");
    warnings.setAttribute("role", "status");
    warnings.append(el("strong", t(issues.length ? "review" : "ready"), "wf-badge" + (issues.length ? " wf-missing" : "")));
    for (const [key,indices] of issues) {
      const shown = indices.slice(0, 6).map(i => "#" + i).join(", ");
      warnings.append(el("p", t(key) + (shown ? " · " + fmt(indices.length) + " · " + shown + (indices.length > 6 ? " …" : "") : "")));
    }
    if (issues.some(([,indices]) => indices.length)) warnings.append(el("p", t("issueGuide"), "wf-note"));
    const save = el("button", t("save"), "action action-primary");
    save.type = "button";
    save.onclick = () => {
      if (disposed || body.hidden) return;
      const link = el("a");
      const file = new Blob([JSON.stringify(report, null, 2) + "\n"], {type: "application/json"});
      const url = URL.createObjectURL(file);
      link.href = url;
      link.download = "studio-game-" + report.sha256.slice(0,12) + ".json";
      try { link.click(); }
      finally { setTimeout(() => URL.revokeObjectURL(url), 1000); }
    };
    const digestBox = el("div");
    const pre = el("pre");
    pre.append(digest);
    digestBox.append(el("h3", "SHA-256"), pre);
    body.append(el("h3", t("title")), summary, warnings);
    if (apk) body.append(el("p", t("apkScope"), "wf-note"));
    if (apk?.epicArm64) body.append(el("p", t("epicNote"), "wf-note"));
    if (sorted.length) body.append(groups);
    body.append(digestBox, el("p", t("scope"), "wf-note"), save, el("p", t("privacy"), "wf-note"));
    body.hidden = false;
  }
  input.onchange = async () => {
    const file = input.files?.[0];
    if (!file || disposed) return;
    reset();
    const active = job = new AbortController();
    choose.disabled = true;
    clear.hidden = bar.hidden = status.hidden = false;
    clear.textContent = t("stop");
    status.textContent = t("checking") + "…";
    bar.value = 0;
    try {
      const report = await inspectPackage(file, {signal: active.signal, progress: value => {
        if (job === active) bar.value = value;
      }});
      if (job !== active) return;
      present(report);
      status.hidden = true;
    } catch (e) {
      if (job === active) status.textContent = t(["malformed", "limits"].includes(e.message) ? e.message : "failed");
    } finally {
      if (job === active) {
        job = null;
        bar.hidden = true;
        clear.textContent = t("clear");
        choose.disabled = false;
      }
    }
  };
  clear.onclick = reset;
  controls.append(input, choose, clear);
  panel.append(el("p", t("intro"), "wf-note"), controls, status, bar, body);
  reset();
  root.replaceChildren(panel);
  return () => { disposed = true; reset(); panel.remove(); };
}
