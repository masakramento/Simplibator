"""Build a local training representation of the exact installed distilled LTX 2.5 checkpoint."""
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import film_training_nf4 as nf4
from film_training_models import checked_hash, comfy_root


MODEL="ltx25-distilled-nf4"
BASE="4b94231e734c1950f8f6826cb8bd8715d94be5b3e04f8256ee060c5bc3886c30"
CONVERTER="8d7798a79c488ac332e714d5c9b79729bb9adb50e8810bcf6fa5713854a19adf"
FILES={"transformer":("diffusion_models/ltx-2.5-22b-distilled-transformer-nvfp4.safetensors",BASE),
       "text":("text_encoders/gemma4-12b-with-proj-ltx-2.5-comfy-int8-convrot.safetensors",
               "6ce688a0aa98a5fa36a9f1e6c3f42152a498cc2b53ee8c15674c64244f91487f"),
       "vae":("vae/ltx-2.5-video-vae-conv-bf16.safetensors","685b06ee3d9b2039647698fc4ea33175112462fc374e2777312c907897dfce8d")}
METADATA=("config.json","index.json","others.safetensors","scheduler/scheduler_config.json",
          "model_index.json","text_encoder_NF4/config.json")
RENAMES=(("av_ca_video_scale_shift_adaln_single","av_cross_attn_video_scale_shift"),
         ("av_ca_a2v_gate_adaln_single","av_cross_attn_video_a2v_gate"),("av_ca_audio_scale_shift_adaln_single","av_cross_attn_audio_scale_shift"),
         ("av_ca_v2a_gate_adaln_single","av_cross_attn_audio_v2a_gate"),("audio_prompt_adaln_single","audio_prompt_adaln"),
         ("prompt_adaln_single","prompt_adaln"),("audio_adaln_single","audio_time_embed"),("adaln_single","time_embed"),
         ("audio_patchify_proj","audio_proj_in"),("patchify_proj","proj_in"),("scale_shift_table_a2v_ca_video","video_a2v_cross_attn_scale_shift_table"),
         ("scale_shift_table_a2v_ca_audio","audio_a2v_cross_attn_scale_shift_table"),("q_norm","norm_q"),("k_norm","norm_k"))


def component(role,full=False):
    name,sha=FILES[role]
    file=comfy_root()/"models"/name
    if file.is_symlink() or not file.is_file() or full and checked_hash(file)!=sha:
        raise ValueError("The installed LTX component differs from the reviewed model.")
    return file


def verify_metadata(folder):
    records=nf4.inventory(json.loads((folder/"upstream-files.json").read_text(encoding="utf8")))
    needed=set(METADATA)
    for name,size,sha in records:
        if name not in needed:
            continue
        p=folder/"models"/name
        st=p.stat()
        if st.st_size!=size or nf4._hash(p,size,st.st_mtime_ns,st.st_ctime_ns,st.st_ino,len(sha)==40)!=sha:
            raise ValueError("The conversion metadata failed verification.")
        needed.remove(name)
    if needed:
        raise ValueError("Missing conversion metadata.")


def renamed(key):
    key=key.removeprefix("model.diffusion_model.")
    for source,dest in RENAMES:
        key=key.replace(source,dest)
    return key


def build():
    from filelock import FileLock
    folder=nf4.root()
    nf4.validate_scripts(folder)
    verify_metadata(folder)
    src=component("transformer",True)
    converter=folder/"trainer/tools/ltx25/5_conversor_LTX25_NF4.py"
    if hashlib.sha256(converter.read_bytes().replace(b"\r\n",b"\n")).hexdigest()!=CONVERTER:
        raise ValueError("The pinned quantization helper changed.")
    sys.path.insert(0,str(folder/"deps"))
    import torch
    import comfy_kitchen as ck
    from safetensors import safe_open
    from safetensors.torch import save_file
    torch.set_num_threads(4)
    convert=runpy.run_path(str(converter))
    source=folder/"models"
    target=folder/"distilled"
    target.mkdir(exist_ok=True)
    with FileLock(target/".build.lock"):
        if (target/"ready.json").is_file():
            try:
                if status(full=True):
                    return
            except (OSError,ValueError,TypeError,KeyError):
                # The revision stays unavailable until the rebuilt files and fresh manifest have been published.
                (target/"ready.json").replace(target/".previous-conversion.json")
        (target/"weights").mkdir(exist_ok=True)
        index=json.loads((source/"index.json").read_text(encoding="utf8"))
        tracked={}
        with safe_open(src,framework="pt",device="cpu") as inp:
            lookup={renamed(k):k for k in inp.keys()}
            completed=0
            for section in ("quantized","unquantized"):
                for name,row in index[section].items():
                    native=lookup[name+".weight"]
                    weight=inp.get_tensor(native)
                    if weight.dtype==torch.uint8:
                        prefix=native.removesuffix(".weight")
                        weight=ck.dequantize_nvfp4(weight.cuda(),inp.get_tensor(prefix+".weight_scale_2").cuda(),
                                                  inp.get_tensor(prefix+".weight_scale").cuda(),torch.bfloat16).cpu()
                    if tuple(weight.shape)!=(row["out_features"],row["in_features"]) or weight.dtype not in (torch.bfloat16,torch.float32):
                        raise ValueError("Native and training projection shapes do not match: "+name)
                    bias=inp.get_tensor(lookup[name+".bias"]) if row["bias"] else None
                    dest=target/"weights"/row["file"]
                    function=convert["quantize_linear" if section=="quantized" else "save_bf16_linear"]
                    function(name,weight,bias,str(dest))
                    row["file_size"]=dest.stat().st_size
                    tracked["weights/"+row["file"]]=checked_hash(dest)
                    completed+=1
                    if completed%100==0:
                        print("Converted",completed,"of 1660",flush=True)
            with safe_open(source/"others.safetensors",framework="pt",device="cpu") as layout:
                state={}
                for key in layout.keys():
                    tensor=inp.get_tensor(lookup[key])
                    if list(tensor.shape)!=layout.get_slice(key).get_shape():
                        raise ValueError("Native and training normalization shapes differ: "+key)
                    state[key]=tensor.contiguous()
                save_file(state,str(target/"others.safetensors"))
        (target/"index.json").write_text(json.dumps(index),encoding="utf8")
        for name in METADATA:
            if name not in ("others.safetensors","index.json"):
                dst=target/name
                dst.parent.mkdir(exist_ok=True)
                shutil.copyfile(source/name,dst)
        for name in METADATA:
            tracked[name]=checked_hash(target/name)
        receipt={"sourceSha256":BASE,"source":FILES["transformer"][0],"converterSha256":CONVERTER,"files":tracked,
                 "digest":hashlib.sha256(json.dumps(tracked,sort_keys=True).encode()).hexdigest(),"linears":completed}
        temp=target/".ready.new"
        temp.write_text(json.dumps(receipt,sort_keys=True),encoding="utf8")
        temp.replace(target/"ready.json")
        print("Distilled NF4 training base ready",receipt["digest"],flush=True)


def status(full=False):
    folder=nf4.root()
    target=folder/"distilled"
    try:
        info=json.loads((target/"ready.json").read_text(encoding="utf8"))
        if info["sourceSha256"]!=BASE or info["converterSha256"]!=CONVERTER or info["linears"]!=1660:
            raise ValueError("Invalid local conversion receipt.")
        for key in FILES:
            component(key,full)
        nf4.validate_scripts(folder)
        if full:
            from film_training_packages import verify_installed
            verify_installed(folder)
            files=info["files"]
            if len(files)!=1660+len(METADATA) or hashlib.sha256(json.dumps(files,sort_keys=True).encode()).hexdigest()!=info["digest"]:
                raise ValueError("The conversion receipt does not match the local training representation.")
            for name,sha in files.items():
                file=(target/name).resolve()
                if not file.is_relative_to(target) or checked_hash(file)!=sha:
                    raise ValueError("The locally derived NF4 base changed.")
        return True
    except (OSError,ValueError,TypeError,KeyError):
        if full:
            raise
        return False


if __name__=="__main__":
    build()
