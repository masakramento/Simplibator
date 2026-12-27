/* Resolve an exact project-local deep link without falling back to another clip. */
export function resolveAnimationSelection(search,clips) {
 const params=new URLSearchParams(search);
 if(!params.has("asset")&&!params.has("version"))return null;
 const asset=params.get("asset"),version=params.get("version"),id=/^[a-f0-9]{32}$/;
 if(!id.test(asset||"")||!id.test(version||"")||params.getAll("asset").length!==1||params.getAll("version").length!==1)
  throw new Error("animation_selection_invalid");
 const clip=clips.find(c=>c.id===asset);
 if(!clip||!(clip.version===version||(clip.versions||[]).some(v=>v.id===version)))
  throw new Error("animation_selection_unavailable");
 return {asset,version};
}
