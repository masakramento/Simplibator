// Saved takes belong to one shot in the open project. Preview is local to the
// player. Only the Director's explicit "Use this take" action changes the cut.
export function unusedTakes(history, shot, selectedTake) {
  return history.filter(item => item.shotId === shot && item.id !== selectedTake);
}

export function shotHistory(api) {
  let shot = null, serial = 0, takes = [], before = null, status = "idle";
  function reset(id) {
    ++serial;
    shot = id;
    takes = [];
    before = null;
    status = "idle";
  }
  async function load(id, more = false) {
    if (shot !== id) reset(id);
    if (!id || (more && (!before || status === "loading"))) return;
    const token = ++serial;
    const params = new URLSearchParams({shot:id});
    if (more) params.set("before", before);
    status = "loading";
    try {
      const result = await api("director/takes?" + params);
      if (token !== serial) return;
      const incoming = result.takes.filter(take => take.shotId === id);
      const combined = more ? [...takes, ...incoming] : incoming;
      takes = [...new Map(combined.map(item => [item.id, item])).values()];
      before = result.nextBefore || null;
      status = "ready";
    } catch (error) {
      if (token !== serial) return;
      status = "failed";
      if (!more) { takes = []; before = null; }
      throw error;
    }
  }
  return {
    reset, load,
    get shot() { return shot; },
    get status() { return status; },
    get more() { return Boolean(before); },
    forShot: id => shot === id ? takes : [],
  };
}

export function mountShotDrafts({$, t, locale, mediaUrl, history, preview, refresh}) {
  const button = $("shot-drafts"), panel = $("shot-draft-panel"), list = $("shot-draft-list");
  const message = $("shot-draft-message"), more = $("shot-draft-more"), back = $("shot-draft-back");
  let shot = null, lastKey;
  function expand(open) {
    panel.hidden = !open;
    button.setAttribute("aria-expanded", String(open));
  }
  button.onclick = () => {
    expand(panel.hidden);
    refresh();
  };
  back.onclick = () => { preview(null); button.focus({preventScroll:true}); };
  more.onclick = async () => {
    const loading = history.load(shot, history.more);
    refresh();
    try { await loading; } catch { /* The panel renders an inline retry. */ }
    refresh();
  };
  function render(id, current, viewing) {
    if (shot !== id) {
      shot = id;
      expand(false);
      lastKey = null;
      list.replaceChildren();
    }
    const saved = history.forShot(id);
    const items = unusedTakes(saved, id, current);
    const failed = history.status === "failed", loading = history.status === "loading";
    const count = items.length + (history.more ? "+" : "");
    $("shot-draft-count").textContent = failed ? "!" : loading && !items.length ? "…" : count;
    const watching = items.some(item => item.id === viewing);
    back.hidden = !watching || !current;
    if (panel.hidden) return;
    message.textContent = t(failed ? "drafts.error" : loading ? "drafts.loading" :
      !items.length ? "drafts.empty" : watching ? "drafts.preview" : "drafts.help");
    more.hidden = !failed && !history.more;
    more.disabled = loading;
    more.textContent = t(failed ? "drafts.retry" : "drafts.more");
    list.hidden = !items.length;
    const key = JSON.stringify([locale(), id, current, history.more, saved.map(item => item.id)]);
    // Polls and playback should not reload thumbnails, steal focus or reset scroll.
    if (lastKey !== key) {
      lastKey = key;
      // Native shots use insertion order. Imported editions may have an
      // independent source order, or only part of the history may be loaded.
      const numbers = new Map();
      if (!history.more && !saved.some(take => take.generationNumber)) {
        saved.forEach((take, index) => numbers.set(take.id, saved.length - index));
      }
      list.replaceChildren(...items.map((take, index) => {
        const card = document.createElement("button");
        card.type = "button";
        card.className = "draft-card";
        card.dataset.take = take.id;
        const poster = mediaUrl(take.previewImage?.url) || mediaUrl(take.first?.url);
        if (poster) {
          const image = document.createElement("img");
          image.alt = "";
          image.loading = "lazy";
          image.src = poster;
          card.append(image);
        }
        const label = document.createElement("strong"), detail = document.createElement("span");
        const number = take.generationNumber ?? numbers.get(take.id);
        label.textContent = Number.isInteger(number) && number > 0
          ? t("drafts.generation", {n:number}) : t("drafts.item", {n:index + 1});
        const duration = new Intl.NumberFormat(locale(), {maximumFractionDigits:2}).format(take.frames / 24);
        detail.textContent = t("drafts.detail", {duration, id:take.id.slice(0,8)});
        card.append(label, detail);
        card.onclick = () => {
          if (shot === id && history.forShot(id).some(item => item.id === take.id)) preview(take.id);
        };
        return card;
      }));
    }
    for (const card of list.children) {
      card.setAttribute("aria-pressed", String(card.dataset.take === viewing));
    }
  }
  return {render};
}
