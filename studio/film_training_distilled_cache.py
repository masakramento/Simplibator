"""Cache actual Comfy LTX image/video latents and projected caption embeddings for the NF4 optimizer."""
import gc
import json
from pathlib import Path
import subprocess
import sys

from film_training_distilled import component
from film_training_models import comfy_root
from film_training_native import mark


def source_pixels(file,frames,side,ffmpeg):
    import numpy as np
    import torch
    if file.suffix==".png":
        from PIL import Image
        with Image.open(file) as img:
            return torch.from_numpy(np.asarray(img.convert("RGB"),dtype=np.float32)/255.).unsqueeze(0)
    result=subprocess.run([ffmpeg,"-v","error","-nostdin","-protocol_whitelist","file","-f","mov","-enable_drefs","0",
                           "-i",str(file),"-an","-frames:v",str(frames),"-threads","1","-pix_fmt","rgb24","-f","rawvideo","-"],
                          check=True,capture_output=True,timeout=90)
    if len(result.stdout)!=frames*side*side*3:
        raise ValueError("A normalized training motion clip has an incomplete frame sequence.")
    pixels=np.frombuffer(result.stdout,dtype=np.uint8).reshape(frames,side,side,3)
    return torch.from_numpy(pixels.astype(np.float32)/255.)


def native_cache(work,spec):
    sys.path.insert(0,str(comfy_root()))
    import torch
    import comfy.sd
    import comfy.utils
    import comfy.model_management as manager
    torch.set_num_threads(5)
    cache=work/"cache"
    cache.mkdir(exist_ok=True)
    opts=spec["options"]
    samples=spec["samples"]
    side=opts["resolution"]
    dtype=torch.bfloat16
    def clear():
        manager.unload_all_models()
        gc.collect()
        manager.soft_empty_cache()
    with torch.no_grad():
        clip=comfy.sd.load_clip(ckpt_paths=[str(component("text"))],embedding_directory=[],clip_type=comfy.sd.CLIPType.LTXV)
        encoded={}
        for prompt in dict.fromkeys(sample["caption"] for sample in samples):
            cond=clip.encode_from_tokens_scheduled(clip.tokenize(prompt))
            tensor,info=cond[0]
            encoded[prompt]=(tensor.detach().cpu().to(dtype),info.get("unprocessed_ltxav_embeds",False))
        del clip,cond,tensor
        clear()
        unet=comfy.sd.load_diffusion_model(str(component("transformer")))
        backbone=unet.model.diffusion_model
        # Gemma has already applied its video/audio projections. Only native connectors are needed next.
        parts=[backbone.video_embeddings_connector,backbone.audio_embeddings_connector]
        if backbone.caption_proj_before_connector:
            parts.extend(x for x in (backbone.caption_projection,backbone.audio_caption_projection) if isinstance(x,torch.nn.Module))
        for part in parts:
            part.to("cuda")
        for prompt,(value,unprocessed) in encoded.items():
            result=backbone.preprocess_text_embeds(value.cuda(),unprocessed=unprocessed).to(dtype).cpu()
            dims=(backbone.cross_attention_dim,backbone.audio_cross_attention_dim)
            if sum(dims)!=result.shape[-1] or not torch.isfinite(result).all():
                raise ValueError("Invalid LTX video/audio conditioning from the installed Gemma and native connectors.")
            vctx,actx=result.split(dims,dim=-1)
            for row in samples:
                if row["caption"]==prompt:
                    base=Path(row["file"]).stem
                    torch.save(vctx.contiguous(),cache/(base+"video_textmt256_reg128_v2.pt"))
                    torch.save(actx.contiguous(),cache/(base+"audio_textmt256_reg128_v2.pt"))
        del part,parts,unet,backbone,value,vctx,actx,result,encoded
        clear()
        state,metadata=comfy.utils.load_torch_file(str(component("vae")),safe_load=True,return_metadata=True)
        vae=comfy.sd.VAE(sd=state,metadata=metadata)
        vae.throw_exception_if_invalid()
        del state
        import ltx25_model
        for i,row in enumerate(samples,1):
            frames=row["frames"]
            file=work/"dataset"/row["file"]
            base=file.stem
            video=vae.encode(source_pixels(file,frames,side,spec.get("ffmpeg"))).detach().cpu().to(dtype)
            if tuple(video.shape)!=(1,128,(frames-1)//8+1,side//32,side//32) or not torch.isfinite(video).all():
                raise ValueError("Invalid LTX native video VAE output.")
            torch.save(video.contiguous(),cache/(base+"_video_latent.pt"))
            audio_len=ltx25_model.audio_latent_length(frames) if file.suffix==".mp4" else 1
            torch.save(torch.zeros((1,128,audio_len),dtype=dtype),cache/(base+"_audio_latent.pt"))
            info={"filename":file.name,"num_frames":frames,"width":side,"height":side,"frame_rate":24.,
                  "media":"image" if file.suffix==".png" else "video","has_audio":False,"prompt":row["caption"]}
            (cache/(base+"_info.json")).write_text(json.dumps(info,ensure_ascii=False),encoding="utf8")
            mark(work,phase="encoding",step=0,steps=opts["steps"],encoded=i,totalSamples=len(samples))
    (cache/"cache_info.json").write_text(json.dumps({"format":"Comfy native LTX 2.5 conditioning","use_audio":False,
        "target_area":side*side,"frame_rate":24.,"model":"ltx25-distilled-nf4"}),encoding="utf8")
