"""Immutable project-local results for repeatable API audio and caption stages."""
import hashlib
import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from director_core import stable_hash
from film_core import film_error
from stage_api import check_content
from stage_runners import verify_wav, parse_srt

KINDS={"voice":"audio","music":"audio","effects":"audio","captions":"captions"}

class StageCache:
    def __init__(self, repo):
        self.repo=repo
        self.root=repo.store.root/"film-stage-cache"

    def key(self, sid, configuration, data):
        return stable_hash([1,sid,configuration["template"],configuration.get("endpointId"),configuration.get("variant",0),
                            configuration.get("workflowDigest"),data])

    def entry(self,key):
        directory=self.root/key
        if not directory.exists():
            return None
        if directory.is_symlink() or not directory.resolve().is_relative_to(self.repo.store.root.resolve()):
            raise film_error("The saved stage artifact path is invalid.","stage_cache",422)
        try:
            receipt=json.loads((directory/"receipt.json").read_text(encoding="utf8"))
            file=directory/"output"
            if (receipt["key"]!=key or file.is_symlink() or file.stat().st_size!=receipt["bytes"]
                    or self.repo.digest(file)!=receipt["sha256"]):
                raise ValueError()
        except (ValueError,TypeError,KeyError,OSError):
            raise film_error("The cached stage result failed verification. Restore its project snapshot before using it.","stage_cache",422) from None
        return file

    def use(self,sid,cfg,payload,invoke):
        key=self.key(sid,cfg,payload["data"])
        role=KINDS[sid]
        file=self.entry(key)
        if file:
            return {"files":{role:file.read_bytes()},"data":{"reuse":"cached","resultKey":key}}
        result=invoke()
        raw=result["files"][role]
        check_content(role,raw)
        self.root.mkdir(exist_ok=True)
        if self.root.is_symlink() or self.root.resolve().parent!=self.repo.store.root.resolve():
            raise film_error("The project stage cache is unavailable.","stage_cache")
        with TemporaryDirectory(prefix=".capture-",dir=self.root) as scratch:
            directory=Path(scratch)/"complete"
            directory.mkdir()
            out=directory/"output"
            out.write_bytes(raw)
            if role=="audio":
                verify_wav(out,payload["data"]["seconds"])
            else:
                parse_srt(raw,payload["data"]["seconds"])
            receipt={"key":key,"stage":sid,"template":cfg["template"],"bytes":len(raw),"sha256":hashlib.sha256(raw).hexdigest()}
            (directory/"receipt.json").write_text(json.dumps(receipt),encoding="utf8")
            try:
                directory.rename(self.root/key)
            except OSError:
                if not self.entry(key):
                    raise
        return {**result,"data":{**result.get("data",{}),"reuse":"generated","resultKey":key}}

    def local_stem(self,sid,cfg,data,target,generate):
        key=self.key(sid,cfg,{"localEngineVersion":1,"inputs":data})
        cached=self.entry(key)
        if cached:
            shutil.copyfile(cached,target)
            details=json.loads((cached.parent/"receipt.json").read_text(encoding="utf8")).get("details",{})
            return {**details,"artifactSource":"cached"}
        details=generate()
        verify_wav(target,data["seconds"])
        self.root.mkdir(exist_ok=True)
        if self.root.is_symlink() or self.root.resolve().parent!=self.repo.store.root.resolve():
            raise film_error("Invalid stage cache path.","stage_cache")
        with TemporaryDirectory(prefix=".stem-",dir=self.root) as scratch:
            ready=Path(scratch)/"complete"
            ready.mkdir()
            stored=ready/"output"
            shutil.copyfile(target,stored)
            receipt={"key":key,"stage":sid,"template":cfg["template"],"bytes":stored.stat().st_size,
                     "sha256":self.repo.digest(stored),"details":details}
            (ready/"receipt.json").write_text(json.dumps(receipt),encoding="utf8")
            try:
                ready.rename(self.root/key)
            except OSError:
                if not self.entry(key):
                    raise
        return {**details,"artifactSource":"generated"}
