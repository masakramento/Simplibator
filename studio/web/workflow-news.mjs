import {api,node,group,button,link} from "./workflow-controls.mjs";

export function newsPanel(locale, setup){
  const t=(en,uk)=>locale==="uk"?uk:en;
  const panel=node("details","","wf-panel"), summary=node("summary"), box=node("div","","wf-stack");
  const title=t("Daily Telegram digest","Щоденний огляд у Telegram");
  summary.textContent=title;
  panel.append(summary,box);
  async function request(action) {
    const body={action,projectId:"legacy"};
    if(["enable","preview"].includes(action))body.locale=locale;
    box.replaceChildren(node("p",t("Checking…","Перевіряю…")));
    try{
      const data=await api("/api/studio-news",body);
      summary.textContent=title+" · "+(data.enabled?t("On","Увімкнено"):t("Off","Вимкнено"));
      const description=node("p",t(
        "Once a day at 10:00 local time or when Studio next runs that day. Check official ComfyUI, Blender and Unreal feeds. Suggestions use this PC’s local profile. No AI requests or automatic installs.",
        "Щодня о 10:00 за місцевим часом або під час наступного запуску Studio цього дня. Офіційні джерела ComfyUI, Blender та Unreal. Поради підібрано на ПК. Без запитів до ШІ й автоматичних встановлень."),"wf-note");
      const actions=group(button(t("Preview here","Переглянути тут"),()=>request("preview")));
      if (data.enabled)actions.append(button(t("Turn off","Вимкнути"),()=>request("disable")));
      else if(data.paired)actions.append(button(t("Send daily to my paired Telegram","Надсилати щодня у мій Telegram"),()=>request("enable"),true));
      else actions.append(button(t("Connect Telegram","Підключити Telegram"),setup,true));
      box.replaceChildren(description,actions);
      if(data.state==="uncertain")box.append(node("p",t("Delivery unconfirmed. No automatic resend.","Доставку не підтверджено. Повторно не надсилаю."),"wf-warning"));
      if(data.failed?.length)box.append(node("p",t("Unavailable · ","Недоступні · ")+data.failed.join(", "),"wf-note"));
      if(data.text)box.append(node("pre",data.text));
      if(data.lastDate)box.append(node("small",t("Last check · ","Остання перевірка · ")+data.lastDate,"wf-note"));
      for(const row of data.history||[]){
        if(row.text===data.text)continue;
        const day=node("details");
        day.append(node("summary",row.date),node("pre",row.text));box.append(day);
      }
      box.append(link(t("Earlier news · November","Попередні новини · листопад"),"/news.html"));
    }catch{box.replaceChildren(node("p",t("Digest unavailable.","Огляд недоступний."),"wf-warning"),button(t("Try again","Спробувати ще раз"),()=>request("status")));}
  }
  void request("status");
  return panel;
}
