"""Dedicated offline LTX 2.5 worker. Pre-cache and optimizer run in separate child lifetimes."""
import json
import math
import os
from pathlib import Path
import runpy
import sys
import threading
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
from film_training_native import mark, watch_parent


def options(spec,work):
    cfg=spec["options"]
    common={"model_id":str(Path(spec["nf4"])/("distilled" if spec.get("distilled") else "models")),"cache_dir":str(work/"cache"),"project_name":"",
            "frame_rate":24.,"trigger_word":"","lora_type":"normal"}
    side=cfg["resolution"]
    precache={**common,"dataset_path":str(work/"dataset"),"target_area":side*side,"max_side":side,"multiple":32,
              "num_frames":1,"video_target_area":side*side,"max_frames":25,"max_seq_len":256,
              "use_audio":False,"precache_offload":"sequential","text_encoder_4bit":True}
    train={**common,"output_dir":str(work/"output"),"total_steps":cfg["steps"],"lora_rank":cfg["rank"],
           "lora_alpha":cfg["rank"],"lr":cfg["learningRate"],"seed":cfg["seed"],"warmup_steps":0,
           "batch_size":1,"grad_accum_steps":1,"max_text_tokens":256,"precision":"bf16","lora_only_attn":True,
           "use_audio_loss":False,"train_audio":False,"preview_every":0,"save_every":0,"activation_offload":True,
           "vram_profile":"auto","park_mode":"auto","vram_headroom_gb":.9,"lora_key_prefix":"diffusion_model."}
    return precache,train


def check_cache(work,samples):
    cache=work/"cache"
    for s in samples:
        stem=Path(s["file"]).stem
        meta=json.loads((cache/(stem+"_info.json")).read_text(encoding="utf8"))
        if (meta["filename"]!=s["file"] or meta["prompt"]!=s["caption"] or meta["num_frames"]!=s["frames"]
                or not (cache/(stem+"_video_latent.pt")).is_file()):
            raise ValueError("The LTX cache differs from the reviewed samples.")


def execute(work,mode):
    spec=json.loads((work/"worker.json").read_text(encoding="utf8"))
    cfg=spec["options"]
    nf4=Path(spec["nf4"])
    scripts=nf4/"trainer/scripts"
    sys.path[:0]=[str(nf4/"deps"),str(scripts)]
    os.environ.update(HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",HF_HUB_DISABLE_TELEMETRY="1",DO_NOT_TRACK="1")
    if spec.get("ffmpeg"):
        os.environ["PATH"]=str(Path(spec["ffmpeg"]).parent)+os.pathsep+os.environ.get("PATH","")
    pre,train=options(spec,work)
    for env,name,options_ in (("LORALAB_PRECACHE_CONFIG","precache.json",pre),("LORALAB_TRAIN_CONFIG","train.json",train)):
        location=work/name
        location.write_text(json.dumps(options_,ensure_ascii=False),encoding="utf8")
        os.environ[env]=str(location)
    if mode=="precache":
        mark(work,phase="encoding",step=0,steps=cfg["steps"],encoded=0,totalSamples=len(spec["samples"]))
        if spec.get("distilled"):
            from film_training_distilled_cache import native_cache
            native_cache(work,spec)
        else:
            runpy.run_path(str(scripts/"1_pre_cache_LTX25.py"),run_name="__main__")
        check_cache(work,spec["samples"])
        mark(work,phase="encoding",step=0,steps=cfg["steps"],encoded=len(spec["samples"]),totalSamples=len(spec["samples"]))
        return
    if mode!="train":
        raise ValueError("Unknown LTX training worker mode.")
    import torch
    from safetensors import safe_open
    from safetensors.torch import save_file
    import training_metrics
    check_cache(work,spec["samples"])
    original=training_metrics.MetricsLog.log
    losses=[]
    def log_step(logger,step,loss,*args,**kwargs):
        original(logger,step,loss,*args,**kwargs)
        value=float(loss)
        if not math.isfinite(value) or step!=len(losses)+1 or step>cfg["steps"]:
            raise ValueError("LTX returned a non-finite loss or invalid optimizer step.")
        losses.append(value)
        mark(work,phase="training",step=step,steps=cfg["steps"],loss=value)
    training_metrics.MetricsLog.log=log_step
    try:
        mark(work,phase="training",step=0,steps=cfg["steps"])
        program=scripts/"2_train_lora_LTX25.py"
        if spec.get("distilled"):
            from diffusers import DiffusionPipeline,FlowMatchEulerDiscreteScheduler
            # Each cached caption already passed through the same two native connector modules as production.
            scheduler=FlowMatchEulerDiscreteScheduler.from_pretrained(nf4/"distilled"/"scheduler",local_files_only=True)
            with patch.object(DiffusionPipeline,"from_pretrained",return_value=SimpleNamespace(connectors=None,scheduler=scheduler)):
                runpy.run_path(str(program),run_name="__main__")
        else:
            runpy.run_path(str(program),run_name="__main__")
    finally:
        training_metrics.MetricsLog.log=original
    if len(losses)!=cfg["steps"]:
        raise ValueError("The native video optimizer ended before the selected number of steps.")
    mark(work,phase="saving",step=cfg["steps"],steps=cfg["steps"],loss=losses[-1])
    output=work/"output"/"LTX25_FINAL_LoRA.safetensors"
    state={}
    changed=0
    with safe_open(output,framework="pt",device="cpu") as file:
        meta=file.metadata() or {}
        if meta.get("format")!="ltx25_lora":
            raise ValueError("Unknown native LTX adapter format.")
        for key in file.keys():
            tensor=file.get_tensor(key)
            if tensor.dtype!=torch.bfloat16 or not torch.isfinite(tensor).all():
                raise ValueError("A video adapter contains invalid weights.")
            if key.endswith(".lora_B.weight") and torch.count_nonzero(tensor).item():
                changed+=1
            state[key]=tensor.contiguous()
    if not changed:
        raise ValueError("The optimizer produced no learned LTX adapter projections.")
    save_file(state,str(work/"adapter.safetensors"),metadata=meta|spec["metadata"])
    result={"losses":losses,"steps":len(losses),"tensors":len(state),"optimizedProjections":changed,
            "peakMemoryBytes":torch.cuda.max_memory_allocated(),"gpu":torch.cuda.get_device_name(),"torchVersion":str(torch.__version__)}
    (work/"result.json").write_text(json.dumps(result),encoding="utf8")


if __name__=="__main__":
    if sys.argv[3:4]==["--managed"]:
        threading.Thread(target=watch_parent,args=(int(sys.argv[4]),),daemon=True).start()
    execute(Path(sys.argv[1]).resolve(strict=True),sys.argv[2])
