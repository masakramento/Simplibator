import {inProjectMedia} from "./project-context.mjs";

const modelUrl = new URLSearchParams(location.search).get("model");
const scene = document.getElementById("scene");
const clips = document.getElementById("animation-name");
const play = document.getElementById("animation-play");
scene.addEventListener("load",()=>{
  const animations=scene.availableAnimations;
  if(!animations?.length)return;
  clips.replaceChildren(...animations.map(name=>new Option(name,name)));
  scene.animationName=clips.value;
  document.getElementById("animation-ui").hidden=false;
});
clips.onchange=()=>{
  scene.animationName=clips.value;
  scene.currentTime=0;
};
play.onclick=()=>{
  if(scene.paused){scene.play();play.textContent="Пауза"}
  else {scene.pause();play.textContent="Пуск"}
};
if (modelUrl && /^\/(?:p\/[a-f0-9]{32}\/)?media\/[a-f0-9]{32}\/[\w.-]+\.glb$/i.test(modelUrl)) {
  const url = new URL(modelUrl, location.origin);
  if (inProjectMedia(url)) scene.setAttribute("src", url.href);
}
