"""One-take local video recipes. Requests contain enums, never paths or arbitrary graphs."""

from dataclasses import dataclass
from pathlib import Path
import hashlib

from film_core import film_error
from film_profile_assets import IntegrityMismatch, root


@dataclass(frozen=True)
class Adapter:
    key: str
    label: str
    digest: str
    trigger: str

    @property
    def filename(self):
        return str(Path("Studio-Action-v1") / f"{self.key}-{self.digest[:10]}.safetensors")

    def verify(self):
        base = root() / "loras"
        path = base / self.filename
        try:
            if path.resolve(strict=True) != path:
                raise IntegrityMismatch()
            with path.open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != self.digest:
                    raise IntegrityMismatch()
        except (OSError, IntegrityMismatch) as exc:
            raise film_error(f"Install or verify the local {self.label} LoRA before rendering.",
                             "action_weights", 409) from exc


PACKS = {
    "ltx": (
        Adapter("ltx-cyber", "Cinematic Sci-Fi Cyberpunk",
                "ef81768ba774a6bb352003c22dba4a78a0440be6f650af36a6e5a62bfe43b733", "C6b4rP8nk"),
        Adapter("ltx-motion", "Better Human Motion",
                "8e2799e1272c18bca341ee3da8f2496bde28e00dfedc624e1e6e691cf5667537", ""),
    ),
    "h3": (
        Adapter("h3-cyber", "Neon Decay",
                "509423bada4422bb13f43eb8d410affbbf59a240307ac51c0b12d174ec91b3e4", "neon-decay"),
        Adapter("h3-motion", "Combat V3",
                "1ae697b52fa8c22e41f7ca77fe1ec681d12122bfd38ecf74d3334abbfc3802f4", "prfight2"),
    ),
}

STRENGTHS = {
    "ltx": {"base": (0, 0), "cyber": (.68, 0), "motion": (0, .60), "combined": (.52, .48)},
    "h3": {"base": (0, 0), "cyber": (.70, 0), "motion": (0, .72), "combined": (.52, .58)},
}


@dataclass(frozen=True)
class Recipe:
    model: str
    preset: str

    @classmethod
    def parse(cls, raw):
        if (not isinstance(raw, dict) or set(raw) != {"model", "preset"}
                or not all(isinstance(v, str) for v in raw.values())
                or raw["preset"] not in STRENGTHS.get(raw["model"], {})):
            raise film_error("Select a supported local model and shot workflow.", "action_recipe", 422)
        return cls(**raw)

    @property
    def adapters(self):
        return [(a, w) for a, w in zip(PACKS[self.model], STRENGTHS[self.model][self.preset]) if w]

    def verify(self):
        for adapter, _ in self.adapters:
            adapter.verify()

    def receipt(self):
        return dict(model=self.model, preset=self.preset, version=1, adapters=[
            dict(name=a.label, sha256=a.digest, strength=w, trigger=a.trigger) for a, w in self.adapters
        ])

    def prompt(self, text):
        tags = [a.trigger for a, _ in self.adapters if a.trigger and a.trigger not in text]
        if self.preset in ("cyber", "combined"):
            tags.append("Cinematic cyberpunk neo-noir, practical rim lights and detailed mechanical surfaces")
        if self.preset in ("motion", "combined"):
            tags.append("Continuous real-time action, readable contact, natural weight transfer and follow-through")
        return ". ".join([*tags, text])

    def attach(self, graph):
        """Apply one chain to every video guider, including both endpoint-guided LTX passes."""
        if not self.adapters:
            return graph
        kind = "LTXVDualCFGGuider" if self.model == "ltx" else "BasicGuider"
        guiders = [v["inputs"] for v in graph.values() if v["class_type"] == kind]
        if not guiders or any(v["model"] != guiders[0]["model"] for v in guiders):
            raise film_error("Incompatible video graph for this adapter chain.", "action_graph", 422)
        previous = guiders[0]["model"]
        for index, (adapter, strength) in enumerate(self.adapters, 810):
            key = str(index)
            if key in graph:
                raise film_error("The adapter slot is occupied.", "action_graph", 422)
            graph[key] = dict(class_type="LoraLoaderModelOnly",
                              inputs=dict(model=previous, lora_name=adapter.filename, strength_model=strength))
            previous = [key, 0]
        for guider in guiders:
            guider["model"] = previous
        return graph


def h3_graph(recipe, prompt, seed, prefix, frames, size, first, last, audio):
    """H3 FL2VA, 17k+5 frame grid. Match the Director guard frame and exact timeline."""
    from bridges import node
    if recipe.model != "h3":
        raise film_error("Expected a MiniMax workflow.", "action_graph", 422)
    width, height = (480, 832) if size[1] > size[0] else (832, 480)
    length = max(124, frames + 1)
    length += (5 - length) % 17
    g = {
        "1": node("UNETLoader", unet_name="minimax_h3_fl2va_pruned_int8_convrot.safetensors", weight_dtype="default"),
        "2": node("CLIPLoader", clip_name="qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors", type="minimax", device="default"),
        "3": node("VAELoader", vae_name="minimax_h3_video_vae_int8_convrot.safetensors"),
        "4": node("VAELoader", vae_name="minimax_h3_audio_vae_fp32.safetensors"),
        "7": node("MiniMaxH3ImageToVideo", clip=["2", 0], vae=["3", 0], width=width, height=height,
                  length=length, prompt=recipe.prompt(prompt)),
        "9": node("BasicGuider", model=["1", 0], conditioning=["7", 0]),
        "10": node("RandomNoise", noise_seed=seed),
        "11": node("KSamplerSelect", sampler_name="res_multistep"),
        "12": node("BasicScheduler", model=["1", 0], scheduler="simple", steps=20, denoise=1.0),
        "13": node("SamplerCustomAdvanced", noise=["10", 0], guider=["9", 0], sampler=["11", 0],
                   sigmas=["12", 0], latent_image=["7", 1]),
        "14": node("VAEDecode", samples=["13", 0], vae=["3", 0]),
        "15": node("ImageFromBatch", image=["14", 0], batch_index=0, length=frames + 1),
        "16": node("ImageScale", image=["15", 0], upscale_method="lanczos", width=size[0], height=size[1], crop="center"),
        "370": node("CreateVideo", images=["16", 0], audio=["8", 0], fps=24.0),
        "75": node("SaveVideo", video=["370", 0], filename_prefix=prefix, format="mp4", codec="auto"),
    }
    if first:
        g["5"] = node("LoadImage", image=first)
        g["6"] = node("ImageScale", image=["5", 0], width=width, height=height, upscale_method="lanczos", crop="center")
        g["7"]["inputs"]["first_frame"] = ["6", 0]
    if last:
        # Keep the end guide on the last visible frame, not at the end of the unused model tail.
        g["20"] = node("LoadImage", image=last)
        g["21"] = node("MiniMaxH3AddGuide", positive=["7", 0], latent=["7", 1], image=["20", 0],
                       vae=["3", 0], frame_idx=audio["lastVisibleFrame"] if audio else frames)
        g["9"]["inputs"]["conditioning"] = ["21", 0]
    if audio:
        g["8"] = node("LoadAudio", audio=audio["masterUpload"])
        g["22"] = node("LoadAudio", audio=audio["conditioningUpload"])
        g["23"] = node("MiniMaxH3AddGuide", positive=g["9"]["inputs"]["conditioning"], latent=["7", 1],
                       audio_vae=["4", 0], audio=["22", 0], frame_idx=0)
        g["9"]["inputs"]["conditioning"] = ["23", 0]
    else:
        g["24"] = node("VAEDecodeAudio", samples=["13", 0], vae=["4", 0])
        g["8"] = node("TrimAudioDuration", audio=["24", 0], start_index=0.0, duration=(frames + 1) / 24)
    return recipe.attach(g)
