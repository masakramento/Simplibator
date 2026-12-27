const names={youtube:"YouTube",facebook:"Facebook",instagram:"Instagram",tiktok:"TikTok"};
const element=(name,text,cls)=>{
  const node=document.createElement(name);
  if(text!==undefined)node.textContent=text;
  if(cls)node.className=cls;
  return node;
};

export function mountSocialAccounts({host,api,locale,onChanged=async()=>{}}){
  if(!host)return {load:async()=>{},refresh:()=>{},destroy:()=>{}};
  if(!document.querySelector('link[href$="social-accounts.css"]')){
    const sheet=element("link");sheet.rel="stylesheet";sheet.href=new URL("./social-accounts.css",import.meta.url).href;
    document.head.append(sheet);
  }
  const t=(en,uk)=>locale?.()==="uk"?uk:en;
  let state,selected="youtube",active=null,flowHost,notice,timer,visible=true,credentialTarget=null,authLink=null;
  let running=false;
  const call=(path,data)=>api("social/accounts"+path,data);
  const note=(value,bad=false)=>{if(notice){notice.textContent=value;notice.classList.toggle("account-error",bad);}};
  function busy(value){
    if(value){
      host.setAttribute("aria-busy","true");
      for(const control of host.querySelectorAll("button:not(:disabled),select:not(:disabled)")){
        control.setAttribute("data-account-busy","");control.disabled=true;
      }
    }else{
      host.removeAttribute("aria-busy");
      for(const control of host.querySelectorAll("[data-account-busy]")){
        control.disabled=false;control.removeAttribute("data-account-busy");
      }
    }
  }
  const withAction=async work=>{
    if(running)return;
    running=true;busy(true);
    try{await work();}
    catch(error){note(error?.message||t("Account action failed.","Не вдалося виконати дію з акаунтом."),true);}
    finally{running=false;busy(false);}
  };
  function button(en,uk,action){
    const b=element("button",t(en,uk));b.type="button";b.addEventListener("click",()=>withAction(action));return b;
  }
  function link(text,url){
    const a=element("a",text);a.href=url;a.target="_blank";a.rel="noopener noreferrer";return a;
  }
  function field(title,kind="text",value=""){
    const wrap=element("label",undefined,"account-field");
    const input=element("input");input.type=kind;input.value=value;input.autocomplete="off";input.spellcheck=false;
    wrap.append(element("span",title),input);return {wrap,input};
  }
  const formatted=n=>n?new Date(n*1000).toLocaleString(locale?.()==="uk"?"uk-UA":"en-GB"):t("No fixed date reported","Без фіксованої дати від провайдера");
  const statuses={connected:()=>t("Connected","Під’єднано"),"refresh-needed":()=>t("Will refresh before use","Оновиться перед використанням"),
    permissions:()=>t("Publishing permission needed","Потрібен дозвіл на публікацію"),
    reconnect:()=>t("Reconnect required","Потрібно під’єднати повторно")};
  const capText=(p,modes)=>p==="tiktok"?(modes||[]).map(k=>k==="direct"?t("Direct Post","Пряма публікація"):t("TikTok inbox","Чернетка у TikTok")).join(" · "):
    (modes||[]).length?t("Video publishing","Публікація відео"):t("No publishing permission","Немає дозволу на публікацію");
  const meta=()=>selected==="facebook"||selected==="instagram";
  function startPolling(flow){
    clearTimeout(timer);
    if(!visible||!flow||!["waiting","checking","binding"].includes(flow.status))return;
    timer=setTimeout(async()=>{
      if(!host.isConnected||!visible)return;
      try{
        const result=await call("/flows/"+flow.id);
        if(!visible||active?.id!==flow.id)return;
        if(result.flow.status!==active.status){active=result.flow;renderFlow();}
        else startPolling(result.flow);
      }catch(e){if(active?.id===flow.id){active=null;renderFlow();note(e.message,true);}}
    },1500);
  }
  function renderFlow(){
    clearTimeout(timer);if(!flowHost)return;flowHost.replaceChildren();
    if(!active||active.provider!==selected)return;
    if(active.status==="failed"){note(active.error||t("The connection failed.","Підключення не вдалося."),true);}
    if(active.status==="waiting"){
      flowHost.append(element("p",t("Complete authorization in your system browser. This request expires ","Завершіть вхід у системному браузері. Запит діє до ")+formatted(active.expiresAt)+"."));
      if(authLink)flowHost.append(link(t("Open the provider page","Відкрити сторінку провайдера"),authLink));
      else flowHost.append(button("Reopen the system browser","Знову відкрити системний браузер",async()=>{
        const response=await call("/open",{flowId:active.id});
        if(!response.opened)note(t("Restart the connection to get a fresh provider link.","Почніть підключення знову, щоб отримати посилання провайдера."),true);
      }));
      if(meta()){
        const url=field(t("Full HTTPS return URL from the address bar","Повна HTTPS-адреса повернення з адресного рядка"),"password");
        url.input.maxLength=18000;
        flowHost.append(url.wrap,button("Verify returned authorization","Перевірити результат авторизації",async()=>{
          const address=url.input.value;url.input.value="";
          const result=await call("/return",{flowId:active.id,callbackUrl:address});active=result.flow;renderFlow();
        }));
      }
    }
    if(["checking","binding"].includes(active.status))flowHost.append(element("p",t("Verifying the outlet with the provider…","Перевіряємо канал у провайдера…")));
    if(active.status==="choose"){
      flowHost.append(element("h4",t("Choose the verified outlet","Виберіть перевірений канал")));
      for(const c of active.choices){
        const row=element("div",undefined,"account-choice");
        const title=c.displayName||c.handle||c.externalId;
        row.append(element("strong",title),element("small",[c.handle,c.parentName,c.externalId].filter((v,i,a)=>v&&v!==title&&a.indexOf(v)===i).join(" · ")),
          element("small",capText(c.provider,c.capabilities)),
          button("Connect this outlet","Під’єднати цей канал",async()=>{
            await call("/choose",{flowId:active.id,choiceId:c.id});
            active=null;credentialTarget=null;authLink=null;await load();await onChanged();note(t("Outlet connected.","Канал під’єднано."));
          }));
        flowHost.append(row);
      }
    }
    flowHost.append(button("Cancel connection","Скасувати підключення",async()=>{
      await call("/cancel",{flowId:active.id});active=null;credentialTarget=null;authLink=null;render();note(t("Connection cancelled.","Підключення скасовано."));
    }));
    if(running)busy(true);
    startPolling(active);
  }

  async function start(account=null){
    const payload={provider:selected};
    if(account)Object.assign(payload,{accountId:account.id,expectedRevision:account.revision});
    const result=await call("/connect",payload);active=result.flow;authLink=result.authorizationUrl;credentialTarget=account;renderFlow();
    const opened=await call("/open",{flowId:active.id});
    note(opened.opened?t("The provider opened in your system browser.","Провайдера відкрито в системному браузері."):
      t("Use the provider link to finish in your browser.","Відкрийте посилання провайдера у своєму браузері."));
  }
  function render(){
    if(!state)return;
    const section=element("section",undefined,"social-accounts");
    const strip=element("div",undefined,"account-toolbar");
    const platform=element("select");platform.setAttribute("aria-label",t("Platform","Платформа"));
    for(const [k,v] of Object.entries(names))platform.add(new Option(v,k));
    platform.value=selected;platform.onchange=()=>withAction(async()=>{
      selected=platform.value;credentialTarget=null;authLink=null;await load();
    });
    strip.append(element("h3",t("Publishing accounts","Акаунти для публікації")),platform);
    section.append(strip);
    notice=element("p","", "account-notice");notice.setAttribute("role","status");section.append(notice);
    const app=state.apps.find(v=>v.provider===selected);
    for(const a of state.accounts.filter(v=>v.provider===selected)){
      const row=element("article",undefined,"account-profile");
      const who=element("div");who.append(element("strong",a.displayName||a.handle||a.externalId),element("small",[a.handle,a.externalId].filter(Boolean).join(" · ")));
      row.append(who,element("span",(statuses[a.status]?.()||a.status),"account-status"),element("small",capText(a.provider,a.capabilities)));
      row.append(element("small",t("Access expires ","Доступ спливає ")+formatted(a.expiresAt)+(a.refreshable?t(" · automatic renewal"," · автоматичне оновлення"):"")));
      if(a.refreshExpiresAt)row.append(element("small",t("Renewal grant expires ","Дозвіл на оновлення спливає ")+formatted(a.refreshExpiresAt)));
      const tools=element("div",undefined,"account-actions");
      tools.append(button("Check with provider","Перевірити у провайдера",async()=>{
        try{
          await call("/verify",{accountId:a.id,consent:true});await load();await onChanged();note(t("Outlet verified.","Канал перевірено."));
        }catch(err){await load();await onChanged();throw err;}
      }),button("Reconnect","Під’єднати знову",()=>start(a)));
      if(meta())tools.append(button("Reconnect with token","Під’єднати знову за токеном",async()=>{
        credentialTarget=a;render();host.querySelector(".account-manual input")?.focus();
      }));
      const remove=element("details");remove.append(element("summary",t("Disconnect","Від’єднати")));
      const revoke=field(t("Also revoke the app grant across projects and devices","Також відкликати дозвіл застосунку для всіх проєктів і пристроїв"),"checkbox");
      remove.append(element("p",t("Remove this outlet from the current project.","Видалити прив’язку каналу з поточного проєкту.")));
      if(!meta())remove.append(revoke.wrap);
      else remove.append(link(t("Manage grants at Meta","Керувати дозволами в Meta"),app.revokeUrl));
      remove.append(button("Confirm disconnection","Підтвердити від’єднання",async()=>{
        const result=await call("/disconnect",{accountId:a.id,expectedRevision:a.revision,revoke:revoke.input.checked,confirmExternalRevocation:revoke.input.checked});
        active=null;await load();await onChanged();note(result.remoteRevocation==="check-provider-settings"?
          t("Disconnected here. Check the grant in provider settings.","Канал від’єднано локально. Перевірте дозвіл у налаштуваннях провайдера."):
          t("Outlet disconnected.","Канал від’єднано."));
      }));
      row.append(tools,remove);section.append(row);
    }
    const settings=element("details",undefined,"account-settings");settings.open=!app.configured;
    settings.append(element("summary",t("Developer app registration","Реєстрація застосунку в провайдера")));
    const instructions=selected==="youtube"?
      t("Enable YouTube Data API v3 and create an OAuth desktop client. The system browser returns to a temporary local port.","Увімкніть YouTube Data API v3 і створіть OAuth-клієнт типу Desktop. Системний браузер повернеться на тимчасовий локальний порт."):
      selected==="tiktok"?t("Register a Desktop app with Login Kit and the Content Posting API. Copy the registered loopback callback exactly.","Зареєструйте застосунок типу Desktop із Login Kit та Content Posting API. Вкажіть точну локальну адресу повернення з реєстрації."):
      t("Use Facebook Login for Business. Enable Page publishing or a Page-linked professional Instagram account. Register a trusted HTTPS return for the native user-token flow.","Використайте Facebook Login for Business. Надайте дозвіл для сторінки Facebook або пов’язаного професійного Instagram. Зареєструйте довірену HTTPS-адресу повернення для входу з користувацьким токеном.");
    settings.append(element("p",instructions),link(t("Open developer console","Відкрити консоль розробника"),app.developerUrl));
    const id=field(selected==="tiktok"?"Client key":t("Client or app ID","Ідентифікатор клієнта або застосунку"),"text",app.clientId);
    id.input.maxLength=200;
    const secret=field(app.secretSet?t("App secret · already stored","Секрет застосунку · вже збережено"):t("App secret","Секрет застосунку"),"password");
    secret.input.maxLength=512;
    settings.append(id.wrap,secret.wrap);
    const redir=field(t("Registered redirect URI","Зареєстрована адреса повернення"),"text",app.redirectUri);
    if(selected!=="youtube")settings.append(redir.wrap);
    const config=field(t("Login for Business configuration ID (if used)","Ідентифікатор конфігурації Login for Business (за наявності)"),"text",app.configId);
    if(meta())settings.append(config.wrap);
    const direct=field("Direct Post","checkbox"),inbox=field(t("TikTok inbox","Чернетка у TikTok"),"checkbox");
    if(selected==="tiktok"){
      direct.input.checked=app.tiktokModes.includes("direct");inbox.input.checked=app.tiktokModes.includes("inbox");
      settings.append(direct.wrap,inbox.wrap);
    }
    settings.append(button("Save on this computer","Зберегти на цьому комп’ютері",async()=>{
      const value={provider:selected,expectedRevision:app.revision||null,clientId:id.input.value.trim(),clientSecret:secret.input.value};
      secret.input.value="";
      if(selected!=="youtube")value.redirectUri=redir.input.value.trim();
      if(meta())value.configId=config.input.value.trim();
      if(selected==="tiktok")value.tiktokModes=[...(direct.input.checked?["direct"]:[]),...(inbox.input.checked?["inbox"]:[])];
      state=await call("/configure",value);render();note(t("Registration stored for this project under your Windows account.","Реєстрацію для цього проєкту збережено під вашим користувачем Windows."));
    }));
    section.append(settings);
    if(app.configured){
      const begin=button("Connect in system browser","Увійти в системному браузері",()=>start());
      section.append(begin);
      if(meta()){
        const manual=element("details",undefined,"account-manual");manual.open=Boolean(credentialTarget);manual.append(element("summary",t("Connect with a Meta access token","Під’єднати за токеном доступу Meta")));
        manual.append(element("p",t("Studio verifies the app, permissions, expiry and selected Page with Meta. A linked professional Instagram account can be selected for Reels.","Студія перевіряє в Meta застосунок, дозволи, термін і сторінку. Для Reels можна вибрати пов’язаний професійний Instagram.")));
        const bearer=field(t("User or Page access token","Токен доступу користувача або сторінки"),"password");
        bearer.input.maxLength=8192;
        manual.append(bearer.wrap,button("Verify token with Meta","Перевірити токен у Meta",async()=>{
          const token=bearer.input.value.trim();bearer.input.value="";
          const value={provider:selected,accessToken:token,consent:true};
          if(credentialTarget)Object.assign(value,{accountId:credentialTarget.id,expectedRevision:credentialTarget.revision});
          const result=await call("/token",value);active=result.flow;authLink=null;renderFlow();
        }));
        section.append(manual);
      }
    }
    flowHost=element("div",undefined,"account-flow");section.append(flowHost);host.replaceChildren(section);renderFlow();if(running)busy(true);
  }
  async function load(){
    visible=true;state=await call("");
    active=state.flows.find(f=>f.provider===selected)||null;if(!active)authLink=null;
    render();return state;
  }
  return {load,refresh:()=>{if(state)render();},destroy:()=>{visible=false;clearTimeout(timer);host.replaceChildren();}};
}
