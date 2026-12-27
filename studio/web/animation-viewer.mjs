import * as THREE from './vendor/three/three.module.js';
import {OrbitControls} from './vendor/three/OrbitControls.js';
import {GLTFLoader} from './vendor/three/GLTFLoader.js';
import {sampleClip} from './animation-core.mjs';
import {inProjectMedia} from './project-context.mjs';

const up=new THREE.Vector3(0,1,0);
const pointA=new THREE.Vector3(), pointB=new THREE.Vector3(), diff=new THREE.Vector3();
const rigColor=0xbba5ff,activeColor=0xffcb78;
function dispose(root){
  const materials=new Set(),geometries=new Set(),textures=new Set();
  root.traverse(obj=>{
    if(obj.geometry)geometries.add(obj.geometry);
    for(const mat of (Array.isArray(obj.material)?obj.material:[obj.material]).filter(Boolean)){
      materials.add(mat);for(const v of Object.values(mat))if(v?.isTexture)textures.add(v);
    }
  });
  for(const t of textures)t.dispose();
  for(const g of geometries)g.dispose();
  for(const m of materials)m.dispose();
}
export class AnimationViewer {
  constructor(canvas,onPick){
    this.onPick=onPick;this.canvas=canvas;this.rig=null;this.clip=null;this.time=0;this.request=0;
    this.selected='';this.meshVisible=true;this.skeletonVisible=true;this.dirty=true;
    this.renderer=new THREE.WebGLRenderer({canvas,alpha:false,antialias:true});
    this.renderer.setPixelRatio(Math.min(devicePixelRatio,1.65));this.renderer.outputColorSpace=THREE.SRGBColorSpace;
    this.scene=new THREE.Scene();this.scene.background=new THREE.Color(0x191b24);
    this.camera=new THREE.PerspectiveCamera(35,1,.001,1e5);
    this.controls=new OrbitControls(this.camera,canvas);this.controls.enableDamping=false;
    this.controls.addEventListener('change',()=>{this.dirty=true});
    this.scene.add(new THREE.HemisphereLight(0xf4efff,0x5c627a,2.1));
    const sun=new THREE.DirectionalLight(0xfff4df,1.8);sun.position.set(3,6,4);this.scene.add(sun);
    this.grid=new THREE.GridHelper(12,24,0x484458,0x2d303b);this.scene.add(this.grid);
    this.root=new THREE.Group();this.scene.add(this.root);
    this.overlay=new THREE.Group();this.scene.add(this.overlay);this.nodes=new Map();this.links=[];this.markers=[];
    const ray=new THREE.Raycaster();let down=null;
    canvas.addEventListener('pointerdown',e=>{if(e.button===0)down=[e.clientX,e.clientY]});
    canvas.addEventListener('pointerup',e=>{if(!down||Math.hypot(e.clientX-down[0],e.clientY-down[1])>5||!this.overlay.visible){down=null;return}
      down=null;const rect=canvas.getBoundingClientRect();ray.setFromCamera({x:2*(e.clientX-rect.left)/rect.width-1,y:1-2*(e.clientY-rect.top)/rect.height},this.camera);
      const hit=ray.intersectObjects([...this.markers,...this.links],false)[0];if(hit)this.onPick(hit.object.userData.id);
    });
    this.resize=new ResizeObserver(()=>{const w=canvas.clientWidth,h=canvas.clientHeight;if(w&&h){this.renderer.setSize(w,h,false);this.camera.aspect=w/h;this.camera.updateProjectionMatrix();this.dirty=true}});
    this.resize.observe(canvas);this.renderer.setAnimationLoop(()=>{if(this.dirty){this.renderer.render(this.scene,this.camera);this.dirty=false}});
  }
  clear(){dispose(this.root);dispose(this.overlay);this.root.clear();this.overlay.clear();this.nodes.clear();this.links=[];this.markers=[]}
  async setRig(rig){
    const request=++this.request;this.clear();this.rig=rig;this.clip=null;
    if(!rig){this.dirty=true;return}
    let file=null;
    if(rig.model){
      const url=new URL(rig.model,location.origin);if(!inProjectMedia(url))throw Error('Некоректна адреса моделі.');
      try{file=await new GLTFLoader().loadAsync(url.href)}catch(e){if(request!==this.request)return;throw Error('Не вдалося прочитати 3D-модель. '+e.message)}
      if(request!==this.request){dispose(file.scene);return}
      this.root.add(file.scene);
      const byIndex=new Map();
      file.scene.traverse(obj=>{const index=file.parser.associations.get(obj)?.nodes;if(index!=null)byIndex.set(String(index),obj)});
      for(const bone of rig.bones){const node=byIndex.get(String(rig.modelNodes?.[bone.id]??bone.id));if(node)this.nodes.set(String(bone.id),node)}
    }
    for(const b of rig.bones){const id=String(b.id);if(!this.nodes.has(id)){const node=new THREE.Object3D();node.userData.generated=true;this.nodes.set(id,node)}}
    for(const b of rig.bones){
      const id=String(b.id),node=this.nodes.get(id);if(node.userData.generated)(this.nodes.get(String(b.parent))||this.root).add(node);
      node.position.fromArray(b.t);node.quaternion.fromArray(b.r);node.scale.fromArray(b.s);
    }
    this.root.updateMatrixWorld(true);const box=new THREE.Box3().setFromObject(this.root);
    for(const node of this.nodes.values())box.expandByPoint(node.getWorldPosition(pointA));
    if(box.isEmpty())box.set(new THREE.Vector3(-.5,0,-.5),new THREE.Vector3(.5,1,.5));
    const dimensions=box.getSize(new THREE.Vector3());this.size=Math.max(dimensions.x,dimensions.y,dimensions.z,.01);this.center=box.getCenter(new THREE.Vector3());
    this.grid.scale.setScalar(this.size/3);this.grid.position.set(this.center.x,box.min.y-.002*this.size,this.center.z);
    const joints=new Set(rig.bones.filter(b=>b.joint).map(b=>String(b.id)));
    const visibleBones=joints.size?rig.bones.filter(b=>joints.has(String(b.id))):rig.bones;
    const bead=new THREE.SphereGeometry(1,10,8),shaft=new THREE.CylinderGeometry(0.4,1,1,7);
    const palette=()=>new THREE.MeshBasicMaterial({color:rigColor,depthTest:false,depthWrite:false});
    for(const b of visibleBones){const id=String(b.id),sphere=new THREE.Mesh(bead,palette());sphere.userData.id=id;sphere.renderOrder=3;sphere.scale.setScalar(this.size*.008);
      this.markers.push(sphere);this.overlay.add(sphere);
      if(b.parent!=null&&this.nodes.has(String(b.parent))&&(!joints.size||joints.has(String(b.parent)))){
        const link=new THREE.Mesh(shaft,palette());link.userData={id,parent:String(b.parent)};link.renderOrder=2;this.links.push(link);this.overlay.add(link)
      }
    }
    this.visibility(this.meshVisible,this.skeletonVisible);this.select(this.selected);this.setPose(this.clip,this.time);this.fit();
  }
  fit(){
    const c=this.center||new THREE.Vector3(),s=this.size||1;
    this.controls.target.copy(c);this.camera.position.copy(c).add(new THREE.Vector3(s*.75,s*.30,s*1.9));
    this.camera.near=Math.max(.00005,s/1500);this.camera.far=Math.max(500,s*200);
    this.camera.updateProjectionMatrix();this.controls.update();this.dirty=true
  }
  visibility(mesh,skeleton){this.meshVisible=mesh;this.skeletonVisible=skeleton;
    this.root.traverse(o=>{if(o.isMesh)o.visible=mesh});this.overlay.visible=skeleton;this.dirty=true}
  select(id){this.selected=String(id??'');for(const o of [...this.links,...this.markers])o.material.color.setHex(o.userData.id===this.selected?activeColor:rigColor);this.dirty=true}
  dispose(){++this.request;this.resize.disconnect();this.controls.dispose();this.renderer.setAnimationLoop(null);this.clear();this.grid.geometry.dispose();this.grid.material.dispose();this.renderer.dispose()}
  setPose(clip,time){
    this.clip=clip;this.time=time;if(!this.rig)return;
    const samples=clip?sampleClip(this.rig,clip,time):{};
    for(const b of this.rig.bones){const node=this.nodes.get(String(b.id));if(!node)continue;const s=samples[b.id]||b;
      node.position.fromArray(s.t);node.quaternion.fromArray(s.r);node.scale.fromArray(s.s)}
    this.root.updateMatrixWorld(true);
    for(const dot of this.markers)this.nodes.get(dot.userData.id).getWorldPosition(dot.position);
    for(const link of this.links){this.nodes.get(link.userData.parent).getWorldPosition(pointA);this.nodes.get(link.userData.id).getWorldPosition(pointB);
      diff.subVectors(pointB,pointA);const len=diff.length();link.visible=len>1e-7;link.position.copy(pointA).lerp(pointB,.5);
      if(len>1e-7){link.quaternion.setFromUnitVectors(up,diff.normalize());const radius=Math.min(this.size*.01,len*.12);link.scale.set(radius,len,radius)}}
    this.dirty=true
  }
}
