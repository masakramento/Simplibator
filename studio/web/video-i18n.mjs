import {createLocalizer} from "./projects-i18n.mjs";

export const videoLocale = createLocalizer({
  en: {
    "video.title": "LTX 2.5 settings",
    "video.preset": "Motion preset",
    "video.standard": "Standard",
    "video.cartoon": "Lively cartoon",
    "video.firstFrame": "First frame",
    "video.textOnly": "Text only",
    "video.media": "Import a PNG",
    "video.loading": "Loading project images…",
    "video.loadError": "Could not load project images. Open Media or try again.",
    "video.missing": "Choose the first frame again or switch to Text only.",
    "video.reload": "Refresh images",
    "video.hint": "Start with one clear action. Describe how it begins, how the character moves, and where the camera stays or moves. PNG up to 32 MiB. Preview: 2 seconds at 24 fps.",
  },
  uk: {
    "video.title": "Налаштування LTX 2.5",
    "video.preset": "Характер руху",
    "video.standard": "Стандартний",
    "video.cartoon": "Жвавий мультфільм",
    "video.firstFrame": "Початковий кадр",
    "video.textOnly": "Тільки текст",
    "video.media": "Імпортувати PNG",
    "video.loading": "Завантажуємо зображення проєкту…",
    "video.loadError": "Не вдалося завантажити зображення проєкту. Відкрийте медіатеку або повторіть спробу.",
    "video.missing": "Виберіть початковий кадр знову або перемкніться на «Тільки текст».",
    "video.reload": "Оновити зображення",
    "video.hint": "Почніть з однієї чіткої дії. Опишіть, як вона починається, як рухається персонаж і що робить камера. PNG до 32 МіБ. Проба: 2 секунди, 24 кадри/с.",
  },
});
