"""Isolated worker for the installed native ComfyUI SD 1.5 trainer. No server or custom nodes are loaded."""
import json
import math
import os
from pathlib import Path
import sys
import threading
import time


def watch_parent(pid):
    if os.name=="nt":
        import ctypes
        from ctypes import wintypes
        kernel=ctypes.WinDLL("kernel32",use_last_error=True)
        kernel.OpenProcess.argtypes=(wintypes.DWORD,wintypes.BOOL,wintypes.DWORD)
        kernel.OpenProcess.restype=wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes=(wintypes.HANDLE,wintypes.DWORD)
        handle=kernel.OpenProcess(0x00100000,False,pid)
        if handle:
            kernel.WaitForSingleObject(handle,0xFFFFFFFF)
    else:
        while os.getppid()==pid:
            time.sleep(1)
    os._exit(83)


def mark(root, **values):
    target = root / "progress.json"
    tmp = root / ".progress.new"
    tmp.write_text(json.dumps(values), encoding="utf-8")
    for attempt in range(8):
        try:
            os.replace(tmp, target)
            break
        except PermissionError:
            if attempt == 7:
                raise
            time.sleep(.015)


def prepared_image(path, resolution):
    import numpy as np
    import torch
    from PIL import Image
    with Image.open(path) as image:
        if image.size != (resolution, resolution):
            raise ValueError("Unexpected dimensions for the normalized training frame.")
        pixels = np.asarray(image.convert("RGB"),dtype=np.float32)/255
    return torch.from_numpy(pixels).unsqueeze(0)


def train(root):
    spec=json.loads((root/"worker.json").read_text(encoding="utf-8"))
    sys.path.insert(0,spec["comfy"])
    # Built-in nodes only; checkpoint/tensor files and captions come from this project's immutable snapshot.
    import torch
    from safetensors.torch import save_file
    import comfy.sd
    import comfy.utils
    import comfy.model_management as manager
    from comfy_extras import nodes_train
    if not torch.cuda.is_available():
        raise ValueError("This local native recipe needs CUDA.")
    cfg=spec["options"]
    seed=cfg["seed"]
    total=cfg["steps"]
    torch.manual_seed(seed)
    torch.cuda.manual_seed_all(seed)
    torch.set_num_threads(min(4,os.cpu_count() or 1))
    mark(root,phase="loading",step=0,steps=total)
    model, clip, vae, _=comfy.sd.load_checkpoint_guess_config(spec["checkpoint"],embedding_directory=[])
    latents,conditions=[],[]
    with torch.no_grad():
        for index, item in enumerate(spec["samples"],1):
            image=prepared_image(root/item["file"],cfg["resolution"])
            latents.append({"samples":vae.encode(image).detach().cpu()})
            conditions.append(clip.encode_from_tokens_scheduled(clip.tokenize(item["caption"])))
            mark(root,phase="encoding",step=0,steps=total,encoded=index,totalSamples=len(spec["samples"]))
    del clip,vae
    manager.unload_all_models()
    torch.cuda.empty_cache()
    comfy.utils.PROGRESS_BAR_ENABLED=False
    current_loss=None
    class ReportingSampler(nodes_train.TrainSampler):
        def __init__(self, *args, loss_callback, **kwargs):
            def observe(loss):
                nonlocal current_loss
                loss_callback(loss)
                current_loss=float(loss)
            super().__init__(*args,loss_callback=observe,**kwargs)
    def progress(value, maximum, preview, **unused):
        if maximum==total:
            mark(root,phase="training",step=int(value),steps=total,loss=current_loss)
    comfy.utils.set_progress_bar_global_hook(progress)
    mark(root,phase="training",step=0,steps=total)
    args={
        "model":[model],"latents":latents,"positive":conditions,"batch_size":[1],"grad_accumulation_steps":[1],
        "steps":[total],"learning_rate":[cfg["learningRate"]],"rank":[cfg["rank"]],"optimizer":["AdamW"],
        "loss_function":["MSE"],"seed":[seed],"training_dtype":["bf16"],"lora_dtype":["fp32"],
        "algorithm":["LoRA"],"gradient_checkpointing":[True],"checkpoint_depth":[1],
        "quantized_backward":[False],"offloading":[False],"existing_lora":["[None]"],
        "bucket_mode":[False],"bypass_mode":[False],
    }
    from unittest.mock import patch
    with patch.object(nodes_train,"TrainSampler",ReportingSampler),torch.inference_mode(False):
        result=nodes_train.TrainLoraNode.execute(**args)
    tensors, history, finished=result.result
    losses=[float(v) for v in history["loss"]]
    if finished!=total or len(losses)!=total or not all(math.isfinite(val) for val in losses):
        raise ValueError("Optimization produced incomplete or non-finite losses.")
    mark(root,phase="saving",step=total,steps=total,loss=losses[-1])
    state={}
    for name, tensor in tensors.items():
        tensor=tensor.detach().to(device="cpu",dtype=torch.float16).contiguous()
        if not torch.isfinite(tensor).all():
            raise ValueError("The trainer returned a non-finite adapter weight.")
        state[name]=tensor
    # LoRA up projections initialize at zero. Require at least one genuine learned weight.
    ups=[tensor for name,tensor in state.items() if name.endswith((".lora_up.weight",".lora_up"))]
    if not ups or not any(torch.count_nonzero(tensor).item() for tensor in ups):
        raise ValueError("The optimizer did not update any LoRA up projections.")
    save_file(state,str(root/"adapter.safetensors"),metadata=spec["metadata"])
    (root/"result.json").write_text(json.dumps({"losses":losses,"steps":total,"tensors":len(state),
          "optimizedProjections":len(ups),"peakMemoryBytes":torch.cuda.max_memory_allocated(),
          "gpu":torch.cuda.get_device_name(),"torchVersion":str(torch.__version__)}),encoding="utf-8")


if __name__=="__main__":
    if sys.argv[2:3] == ["--managed"]:
        threading.Thread(target=watch_parent,args=(int(sys.argv[3]),),daemon=True).start()
    train(Path(sys.argv[1]).resolve(strict=True))
