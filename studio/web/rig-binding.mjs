function element(tag,text) {
  const node=document.createElement(tag);
  if(text)node.textContent=text;
  return node;
}

function labeled(text,control) {
  const label=element("label",text);
  label.append(control);
  return label;
}

export function showMesh(host,binding) {
  const frame=element("iframe");
  frame.src="./viewer.html?model="+encodeURIComponent(binding.model);
  frame.title="3D-модель зі скелетом і кліпами";
  frame.className="mesh-view";
  const report=binding.report;
  const method=report.method==="automatic"?"Автоматичні ваги Blender":
    report.fallback_vertices?"Автоматичні ваги з розподілом за відстанню":"Автоматичні ваги";
  const info=element("p",method+" · "+report.vertices+" вершин");
  info.className="mesh-info";
  const links=element("div");
  links.className="mesh-downloads";
  for(const [url,label,filename] of [[binding.model,"Завантажити GLB","character.glb"],[binding.blend,"Завантажити Blender","character.blend"]]){
    const anchor=element("a",label);
    anchor.href=url;
    anchor.download=filename;
    links.append(anchor);
  }
  host.replaceChildren(frame,info,links);
}

export function meshForm(host,{hasMesh,binding,submit}) {
  const form=element("form");
  form.className="rig-form";
  const description=element("p","Студія запише ваги вершин і збереже нову версію з усіма кліпами скелета.");
  description.className="mesh-info";
  const source=element("select");
  if(hasMesh)source.add(new Option("Сітка з попередньої версії","previous"));
  source.add(new Option("Демонстраційний манекен за цим скелетом","demo"));
  source.add(new Option("Власна модель GLB","upload"));
  const file=element("input");
  file.type="file";
  file.accept=".glb,model/gltf-binary";
  const fileRow=labeled("GLB до 64 МБ",file);
  const tuning=element("details");
  const fit=element("select");
  fit.add(new Option("Вирівняти за висотою, центром і підлогою","height"));
  fit.add(new Option("Використати координати моделі","none"));
  fit.value=binding?.fit?.fit||"height";
  const grid=element("div");
  grid.className="mesh-options";
  grid.append(labeled("Вирівнювання",fit));
  const previous=binding?.fit;
  const options={};
  for(const [key,label,value,min,max,step] of [
    ["scale","Масштаб",previous?.scale??1,.05,20,.01],
    ["yaw","Поворот, °",previous?.yaw??0,-180,180,1],
    ["x","Зсув X, м",previous?.offset?.[0]??0,-100,100,.01],
    ["y","Зсув Y, м",previous?.offset?.[1]??0,-100,100,.01],
    ["z","Зсув Z, м",previous?.offset?.[2]??0,-100,100,.01],
  ]){
    const input=element("input");
    Object.assign(input,{type:"number",required:true,value,min,max,step});
    options[key]=input;
    grid.append(labeled(label,input));
  }
  tuning.append(element("summary","Вирівнювання моделі"),grid);
  const tip=element("p","Виберіть GLB без попереднього ригу у фронтальній позі. Результат можна уточнити, змінивши вирівнювання.");
  tip.className="mesh-info";
  const state=element("p");
  state.className="mesh-info";
  state.role="status";
  const apply=element("button","Прив’язати");
  apply.className="primary";
  apply.type="submit";
  form.append(description,labeled("Джерело сітки",source),fileRow,tip,tuning,state,apply);
  function change(){
    fileRow.hidden=source.value!=="upload";
    file.required=!fileRow.hidden;
    tuning.hidden=source.value==="demo";
    tip.hidden=source.value==="demo";
  }
  source.onchange=change;
  change();
  form.onsubmit=async event=>{
    event.preventDefault();
    const params={source:source.value,fit:fit.value};
    for(const [key,input] of Object.entries(options))params[key]=input.value;
    const selected=source.value==="upload"?file.files[0]:null;
    if(selected&&!/\.glb$/i.test(selected.name)){
      state.textContent="Виберіть файл із розширенням .glb.";
      return;
    }
    apply.disabled=true;
    state.textContent="Blender розподіляє ваги та перевіряє модель…";
    try{showMesh(host,await submit(params,selected))}
    catch(error){state.textContent=error.message}
    finally{apply.disabled=false}
  };
  host.append(form);
}
