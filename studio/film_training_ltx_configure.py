"""Configure the extracted kit on its training host. Requires PyYAML from the upstream trainer."""
import argparse
import hashlib
import json
from pathlib import Path


REVISION = "c3a7efb18256cba2d76cc32f5b47811d7c9ad642"
MODEL_REVISION = "69ecadd4932572caf956135d41cbcdbd697aa442"
RECIPE_SHA = "8ed5225dc3a122029a3a10193874ccfdf4597ceb42e81a900900907ed6827c03"
COMPONENTS = {
    "model_path": ("diffusion_models/ltx-2.5-22b-dev-transformer-bf16.safetensors", 42018190584,
                   "792a2bad501ca03262c0bc2ce7a2949e85b142ce18e30894aad5bc849c8e7584"),
    "text_encoder_path": ("text_encoders/gemma4-12b-with-proj-ltx-2.5-bf16.safetensors", 26263858182,
                          "ef7243612fdae7a75cb4d5cee9433e81380675fb6c213bd98ae74a9cd16561d1"),
    "video_vae_path": ("vae/ltx-2.5-video-vae-bf16.safetensors", 1472223346,
                       "847e14ca7f3355debca0cea4eaa24ac0fbcdf0061da054ac89ca638a869ddba3"),
    "audio_vae_path": ("vae/ltx-2.5-audio-vae-bf16.safetensors", 364866540,
                       "c52733d37f6a7fb7949c3dc0fb468c6cb2169e4d836983a73babb9f0d54837a5"),
}


def digest(path):
    with path.open("rb") as inp:
        return hashlib.file_digest(inp, "sha256").hexdigest()


def configure(config, kit, models, manifest):
    strategy = config["training_strategy"]
    strategy["model"].update({key:str(models/file) for key,(file,_,_) in COMPONENTS.items()})
    strategy.pop("audio",None)
    strategy["lora"]["target_modules"] = [f"{attention}.{target}" for attention in ("attn1","attn2")
                                           for target in ("to_k","to_q","to_v","to_out.0")]
    kinds = {row["kind"] for row in manifest["accepted"]}
    frames = ([1] if "image" in kinds else []) + ([25] if "video" in kinds else [])
    strategy["data"].update(dataset_file=str(kit/"dataset.json"), preprocessed_data_root=str(kit/"cache"),
                            resolution_buckets=[[512,512,count] for count in frames], skip_audio=True)
    strategy["validation"]["generate_audio"] = False
    strategy["validation"]["samples"] = [{"prompt":row["caption"]} for row in
                                         (manifest["validation"] or manifest["accepted"])[:2]]
    strategy["validation"]["video_dims"] = [512,512,25]
    config["validation"].update(skip_initial_validation=True,interval=None)
    config["wandb"].update(enabled=False,log_validation_videos=False)
    config["output_dir"] = str(kit/"outputs")
    config["optimization"]["batch_size"] = 1
    return config


def main():
    import yaml
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trainer",type=Path,help="LTX-2/packages/ltx-trainer at the revision listed in README.md")
    parser.add_argument("models",type=Path,help="root containing the pinned diffusion_models, text_encoders and vae files")
    args=parser.parse_args()
    kit=Path(__file__).resolve().parent
    recipe=args.trainer.resolve()/"configs/t2v_lora_low_vram.yaml"
    if digest(recipe)!=RECIPE_SHA:
        parser.error("This kit requires the exact pinned official low-VRAM recipe cited in README.md.")
    models=args.models.resolve()
    for name,size,sha in COMPONENTS.values():
        path=models/name
        if not path.is_file() or path.stat().st_size!=size or digest(path)!=sha:
            parser.error(f"Missing or changed pinned LTX component: {name}")
    manifest=json.loads((kit/"manifest.json").read_text(encoding="utf8"))
    for row in manifest["accepted"]+manifest["validation"]:
        path=(kit/row["file"]).resolve()
        if not path.is_relative_to(kit) or digest(path)!=row["sha256"]:
            parser.error("A reviewed character sample changed on disk.")
    cfg=configure(yaml.safe_load(recipe.read_bytes()),kit,models,manifest)
    from ltx_trainer.config import LtxTrainerConfig
    LtxTrainerConfig.from_dict(cfg,mode="preprocess")
    target=kit/"training.yaml"
    target.write_text(yaml.safe_dump(cfg,sort_keys=False,allow_unicode=True),encoding="utf8")
    print(target)


if __name__=="__main__":
    main()
