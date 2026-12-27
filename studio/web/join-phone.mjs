import qrCode from "./join-qrcode.mjs";

export const origin = "https://simplibator.com";
const address = /^https:\/\/simplibator\.com\/#phone=[A-Za-z0-9_-]{43}$/;

// Draw opaque modules directly. The invitation never becomes a DOM URL or a request.
export function drawInvitation(canvas, url) {
  if (typeof url !== "string" || !address.test(url)) throw Error("address");
  const matrix = qrCode(0, "Q");
  matrix.addData(url, "Byte");
  matrix.make();
  const width = matrix.getModuleCount(), size = 5, margin = 4;
  canvas.width = canvas.height = size * (width + margin * 2);
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = "#fff";
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.fillStyle = "#000";
  for (let y = 0; y < width; y++) for (let x = 0; x < width; x++) {
    if (matrix.isDark(y, x)) ctx.fillRect((x + margin) * size, (y + margin) * size, size, size);
  }
}

export function phoneInvitation($, t, call) {
  let link, serial = 0, notice = "", pending = false, deadline = 0, timer;
  function clear(message = "") {
    serial++;
    clearTimeout(timer);
    pending = false;
    deadline = 0;
    notice = message;
    $("qr").width = $("qr").height = 0;
    $("digits").textContent = $("address").textContent = $("expires").textContent = "";
    $("fallback").open = false;
    update();
  }
  function update() {
    $("phone").hidden = !link;
    $("invite").hidden = !!deadline || pending;
    $("hide").hidden = !deadline && !pending;
    $("invitation").hidden = !deadline;
    $("mail").textContent = t(notice);
    if (deadline) {
      const seconds = Math.ceil((deadline - Date.now()) / 1000);
      if (seconds <= 0) return clear("expired");
      $("expires").textContent = t("expires") + " " + Math.floor(seconds/60) + ":" + String(seconds%60).padStart(2,"0");
      clearTimeout(timer);
      timer = setTimeout(update, 1000);
    }
  }
  function sync(status, unavailable) {
    const next = !unavailable && status?.remote === true && status.mobile === true && status.origin === origin &&
      status.state === "online" && typeof status.id === "string" && status.id ? status.id : null;
    if (link !== next) {
      link = next;
      clear();
    } else update();
  }
  $("invite").onclick = async () => {
    if (!link || pending || deadline || document.hidden) return;
    const turn = ++serial, start = Date.now();
    pending = true;
    notice = "inviting";
    update();
    try {
      const result = await call("invite", {id:link, confirm:true});
      if (turn !== serial) return;
      if (document.hidden) return clear();
      const {url, code, expiresIn, mailed} = result;
      if (typeof code !== "string" || !/^[0-9]{6}$/.test(code) ||
          !Number.isInteger(expiresIn) || expiresIn < 1 || expiresIn > 600 ||
          typeof mailed !== "boolean" || typeof url !== "string" || !address.test(url)) throw Error();
      deadline = start + expiresIn * 1000;
      if (deadline <= Date.now()) return clear("expired");
      try { drawInvitation($("qr"), url); $("qr").hidden = false; }
      catch { $("qr").hidden = true; $("fallback").open = true; }
      $("address").textContent = url;
      $("digits").textContent = code;
      notice = mailed ? "mailed" : "notMailed";
      pending = false;
      update();
    } catch {
      if (turn === serial) clear("inviteError");
    }
  };
  $("hide").onclick = () => clear();
  return {sync, clear};
}
