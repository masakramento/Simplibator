"""Character sheet HTTP DTOs and adapters inside the selected Film."""
from director_core import MediaRef
from film_character_capture import CaptureJobs, CLIP_TYPES, to_png
from film_character_plan import catalogue, directions
from film_characters import CharacterLibrary, MAX_BYTES
from film_core import film_error, identifier, integer
from project_core import MediaService
from store import Conflict

def get_characters(director, tail):
    library=CharacterLibrary(director.repo)
    if tail=="":
        return {"characters":library.list(), **catalogue(), "jobs":CaptureJobs(director).list()}
    parts=tail.lstrip("/").split("/")
    if len(parts)==2 and parts[0]=="job":
        return {"job":CaptureJobs(director).state(identifier(parts[1],"Choose a reference batch."))}
    if len(parts)==2 and parts[1]=="history":
        return {"revisions":library.history(parts[0])}
    if len(parts)==2 and parts[1]=="motion":
        from film_character_motion import CharacterMotion
        return CharacterMotion(director.repo).read(parts[0])
    if len(parts) in (1,2):
        return {"character":library.get(parts[0],parts[1] if len(parts)==2 else None)}
    raise film_error("Unknown character sheet route.","character_route",404)

def post_characters(director, tail, payload):
    repo=director.repo
    library=CharacterLibrary(repo)
    key,rev=payload.get("characterId"),payload.get("revision")
    parts=tail.lstrip("/").split("/")
    if len(parts)==3 and parts[1]=="motion" and parts[2] in {"prepare","bind"}:
        from film_character_motion import CharacterMotion
        identifier(parts[0],"Choose a character.")
        if key is not None and key!=parts[0]:
            raise film_error("The request character differs from the selected character.","motion_character")
        motion=CharacterMotion(repo)
        return getattr(motion,parts[2])(parts[0],payload)
    if tail=="/create":
        return {"character":library.create(payload)}
    if tail=="/edit":
        return {"character":library.edit(payload)}
    if tail=="/attach":
        return {"character":library.attach(key,rev,payload.get("asset"),payload)}
    if tail=="/review":
        return {"character":library.review(payload)}
    if tail=="/generate":
        return {"job":CaptureJobs(director).start(payload)}
    if tail=="/cancel":
        return {"job":CaptureJobs(director).cancel(payload.get("jobId"))}
    character=library.get(key,rev)
    if tail=="/use-frame":
        state,_=repo.snapshot()
        if not state["plan"] or state["revision"]!=payload.get("expectedPlan") or library.get(key)["revision"]!=rev:
            raise Conflict("The Film or character sheet changed. Reload the selection.")
        side=payload.get("side")
        shot=next((s for s in state["plan"]["shots"] if s["id"]==payload.get("shot")),None)
        sample=next((s for s in character["items"] if s["id"]==payload.get("sample")),None)
        if side not in ("first","last") or not shot or not sample or sample["kind"]!="image":
            raise film_error("Select an image, a Film shot and the guide to set.","character_guide")
        ref=MediaRef.parse(sample["asset"])
        item=repo.media.find(ref.asset,ref.revision)
        if item["mime"]!="image/png":
            source,_=repo.pin(ref,("image/jpeg","image/webp"),MAX_BYTES,True)
            with repo.staging() as work:
                frame=work/"frame.png"
                to_png(director.media.film,source.path,frame)
                asset=repo.publish_frame(work,frame.stat().st_size,"Character guide.png")
                ref=MediaRef(asset["id"],asset["revision"])
        shot[side]=ref.dto()
        return {"director":director.save({"expectedRevision":state["revision"],"plan":state["plan"]})}
    if tail=="/prompt":
        index=integer(payload.get("index",0),0,599,"Choose a capture variation.")
        return directions(character,payload.get("category"),payload.get("detail"),index,payload.get("angle") or None)
    if tail not in ("/frame","/take"):
        raise film_error("Unknown character action.","character_route",404)
    if library.get(key)["revision"]!=rev:
        raise Conflict("Reload the sheet before adding a clip or frame.")
    if tail=="/take":
        take=repo.take(identifier(payload.get("take"),"Choose a saved Director take."))
        source=repo.verified(take["sha256"],take["url"])
        with source.open("rb") as stream:
            asset=MediaService(repo.media).import_file(stream,source.stat().st_size,"Character motion take.mp4")
        receipt={"type":"director-take","take":take["id"],"sha256":take["sha256"]}
    else:
        ref=MediaRef.parse(payload.get("asset"))
        if not ref:
            raise film_error("Choose a project clip to capture a frame.","character_clip")
        source,_=repo.pin(ref,CLIP_TYPES,MAX_BYTES,True)
        index=integer(payload.get("frame"),0,216000,"Choose a valid clip frame from zero.")
        with repo.staging() as work:
            dest=work/"frame.png"
            to_png(director.media.film,source.path,dest,index)
            asset=repo.publish_frame(work,dest.stat().st_size,"Character frame "+str(index)+".png")
        receipt={"type":"clip-frame","asset":ref.dto(),"frame":index,"sha256":source.sha256}
    return {"character":library.attach(key,rev,{"asset":asset["id"],"revision":asset["revision"]},payload,origin=receipt)}
