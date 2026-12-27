"""Produce a portable, local Lightricks training kit from one immutable Film character revision."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile, ZIP_STORED

from film_characters import CharacterLibrary, MAX_BYTES
from film_training_ltx_configure import COMPONENTS, MODEL_REVISION, REVISION
from film_training_models import boundary_dir, fault, hash_file, tables
from store import now


def write_json(archive, path, data):
    archive.writestr(path,json.dumps(data,indent=2,ensure_ascii=False).encode("utf8"))


def write_reviewed(archive,group,item):
    file=item["path"]
    if file.suffix.lower() not in {".png",".jpg",".jpeg",".webp",".mp4",".webm"}:
        raise fault("Unknown media type in this training kit.", "training_source")
    name=group+"/"+item["id"]+file.suffix.lower()
    sha=hashlib.sha256()
    count=0
    with file.open("rb") as source, archive.open(name,"w",force_zip64=True) as dest:
        while chunk:=source.read(1024*1024):
            count+=len(chunk)
            if count>MAX_BYTES:
                raise fault("A reviewed media file exceeds its import limit.", "training_source")
            dest.write(chunk)
            sha.update(chunk)
    if sha.hexdigest()!=item["sha256"]:
        raise fault("A reviewed character sample changed during export.", "training_source")
    return {"id":item["id"],"file":name,"kind":item["kind"],"caption":item["caption"],"sha256":item["sha256"]}


def instructions():
    files="\n".join("- "+name for name,_,_ in COMPONENTS.values())
    return f"""# Character LoRA training for LTX 2.5

This kit contains the original reviewed project media. `dataset.json` lists the training split.
Held-out references are stored separately in `validation/` and listed in `manifest.json`.

Use a Linux/CUDA machine appropriate for the official INT8 low-VRAM recipe (about 32 GB VRAM).
Obtain the following four files under their listed subdirectories from
https://huggingface.co/Lightricks/LTX-2.5/tree/{MODEL_REVISION}.
Lightricks distributes the LTX checkpoint and projected encoder under the
[LTX-2.x Community License](https://github.com/Lightricks/LTX-2/blob/{REVISION}/LICENSE-2_x).
Google DeepMind releases the Gemma 4 12B backbone under Apache-2.0.
[Google model card](https://huggingface.co/google/gemma-4-12B) · [Google Gemma 4 license](https://gemma.ai/resources/apache-2/)

{files}

Extract this kit. With KIT and MODELS set to the absolute kit and model directories:

```sh
git clone https://github.com/Lightricks/LTX-2
cd LTX-2 && git checkout {REVISION}
cd packages/ltx-trainer
uv sync
uv run python "$KIT/configure.py" "$PWD" "$MODELS"
uv run python scripts/preprocess.py "$KIT/training.yaml"
uv run python scripts/train.py "$KIT/training.yaml"
```

The configurator verifies the official recipe, all four weight hashes and dataset hashes before writing
`training.yaml`. The reviewed captions already include the character trigger. The recipe trains video
attention, keeps audio disabled and uses batch size 1 with a 1-frame bucket for stills and a 25-frame
bucket for video. Provide at least 25 decodable frames in each motion clip. For shorter clips adjust
the video bucket to a supported 8n+1 length before preprocessing. Review the official recipe's steps
and checkpoint interval for your dataset. Checkpoints go into `outputs/` inside the kit.

The trainer and weights are obtained from their publishers. This export stays on the current computer
until you choose to transfer it. It is a training recipe, and only an actual training run produces weights.
"""


def prepare_kit(repo,character,revision):
    dataset=CharacterLibrary(repo).dataset(character,revision)
    if not dataset["items"]:
        raise fault("Accept at least one captioned image or video for the training kit.", "training_dataset")
    tables(repo)
    key=uuid4().hex
    folder=boundary_dir(repo.store.root,"film-training",True)
    with TemporaryDirectory(dir=folder,prefix=".kit-") as temp:
        out=Path(temp)/"publish"
        out.mkdir()
        target=out/"ltx-training.zip"
        with ZipFile(target,"x",compression=ZIP_STORED,allowZip64=True) as archive:
            train=[write_reviewed(archive,"media",i) for i in dataset["items"]]
            heldout=[write_reviewed(archive,"validation",i) for i in dataset.get("validationItems",[])]
            manifest={"schema":1,"model":"ltx25","characterId":character,"revision":revision,
                      "trigger":dataset["trigger"],"baseRevision":MODEL_REVISION,"trainerRevision":REVISION,
                      "weights":COMPONENTS,"accepted":train,"validation":heldout}
            write_json(archive,"manifest.json",manifest)
            write_json(archive,"dataset.json",[{"video":r["file"],"caption":r["caption"]} for r in train])
            archive.write(Path(__file__).with_name("film_training_ltx_configure.py"),"configure.py")
            archive.writestr("README.md",instructions().encode("utf8"))
        item={"id":key,"characterId":character,"revision":revision,"name":dataset["name"],"model":"ltx25",
              "acceptedSamples":len(train),"validationSamples":len(heldout),"sha256":hash_file(target),
              "bytes":target.stat().st_size,"url":f"/media/{key}/ltx-training.zip","created":now()}
        with repo.store.connection() as con:
            con.execute("INSERT INTO film_training_kits VALUES (?,?,?,?)",(key,character,item["created"],json.dumps(item)))
            out.rename(repo.store.media/key)
    return item
