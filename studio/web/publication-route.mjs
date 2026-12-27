// A failed review request never falls back to direct publishing.
export async function submitPublication(api, payload) {
  if (!payload?.projectId || payload.confirmed !== true ||
      typeof payload.telegramReview !== "boolean") {
    throw new TypeError("Missing publishing decision");
  }
  const route=payload.telegramReview ? "publishing/review" : "publishing/submit";
  return api(route, payload);
}
