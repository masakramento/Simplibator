"""Prepare decoded, metadata-free training images from an accepted immutable character dataset."""
from fractions import Fraction
import hashlib

from film_ffmpeg import FFmpegFilm, duration, run
from film_training_models import fault


def snapshot_source(item,path):
    expected=item["sha256"]
    sha=hashlib.sha256()
    source=item["path"]
    with source.open("rb") as inp, path.open("xb") as output:
        count=0
        while data:=inp.read(1024**2):
            count+=len(data)
            if count>128*1024**2:
                raise fault("A character source exceeded its imported file limit.","training_source")
            output.write(data)
            sha.update(data)
    if sha.hexdigest()!=expected:
        raise fault("The accepted source changed during dataset preparation.","training_source")
    return path


def normalize_image(raw,out,resolution):
    from PIL import Image,ImageOps
    with Image.open(raw) as image:
        if image.width*image.height>32_000_000:
            raise fault("The image exceeds the local training decoder pixel limit.","training_source")
        image=ImageOps.exif_transpose(image).convert("RGB")
        image=ImageOps.contain(image,(resolution,resolution),Image.Resampling.LANCZOS)
        frame=Image.new("RGB",(resolution,resolution),image.getpixel((0,0)))
        frame.paste(image,((resolution-image.width)//2,(resolution-image.height)//2))
        frame.save(out,format="PNG")


def video_length(film,raw,work):
    if not film.probe or not film.probe.is_file():
        raise fault("FFmpeg and FFprobe are required for character motion clips.","training_source")
    info=film.inspect(raw,work)
    video=next((s for s in info["streams"] if s["codec_type"]=="video" and not s.get("disposition",{}).get("attached_pic")),None)
    if not video or not 0<int(video["width"])*int(video["height"])<=32_000_000:
        raise fault("The training clip has no supported video stream.","training_source")
    length=duration(video,info["format"])
    if length is None or length>3600:
        raise fault("The training clip does not have a supported timeline.","training_source")
    return length


def video_times(film,raw,work):
    length=video_length(film,raw,work)
    if length<Fraction(3,4):
        return [0.0]
    return [round(float(length*f),5) for f in (Fraction(1,6),Fraction(1,2),Fraction(5,6))]


def prepare_samples(dataset,work,resolution,encoder,check):
    if not dataset["items"]:
        raise fault("Accept at least one captioned character reference before training.","training_dataset")
    film=FFmpegFilm(encoder)
    files=[]
    manifest=[]
    for num,item in enumerate(dataset["items"]):
        check()
        suffix=item["path"].suffix.lower()
        if suffix not in (".png",".jpg",".jpeg",".webp",".mp4",".webm"):
            raise fault("The accepted sample type has no local training decoder.","training_source")
        src=snapshot_source(item,work/f"source-{num}{suffix}")
        try:
            times=[None] if item["kind"]=="image" else video_times(film,src,work)
            prepared=[]
            for index,seconds in enumerate(times):
                check()
                target=work/f"ref-{num:04}-{index}.png"
                if seconds is None:
                    normalize_image(src,target,resolution)
                else:
                    scale=f"scale={resolution}:{resolution}:force_original_aspect_ratio=decrease,pad={resolution}:{resolution}:(ow-iw)/2:(oh-ih)/2"
                    run([film.encoder,"-nostdin","-v","error","-xerror","-threads","2","-ss",str(seconds),
                         *film.input_options(src),"-i",src,"-map","0:v:0","-an","-vf",scale,"-frames:v","1",
                         "-threads","1","-map_metadata","-1",target],work,60,"Could not decode a character training frame.")
                    if not target.is_file():
                        raise fault("A selected frame is missing from a reviewed video.","training_source")
                files.append({"file":target.name,"caption":item["caption"]})
                resource={"file":target.name,"sha256":hashlib.sha256(target.read_bytes()).hexdigest()}
                if seconds is not None:
                    resource["sourceSeconds"]=seconds
                prepared.append(resource)
            manifest.append({"id":item["id"],"kind":item["kind"],"sha256":item["sha256"],"caption":item["caption"],
                             "frames":prepared})
        finally:
            src.unlink(missing_ok=True)
    return files,manifest


def prepare_video_samples(dataset,work,resolution,encoder,check):
    """Produce normalized image/caption pairs and real, contiguous 24-fps motion windows for the NF4 trainer."""
    data=work/"dataset"
    data.mkdir()
    film=FFmpegFilm(encoder)
    samples=[]
    manifest=[]
    for index,item in enumerate(dataset["items"]):
        check()
        src=snapshot_source(item,work/("source-"+str(index)+item["path"].suffix.lower()))
        row={"id":item["id"],"kind":item["kind"],"sha256":item["sha256"],"caption":item["caption"],"frames":[]}
        try:
            if item["kind"]=="image":
                target=data/f"ref-{index:04}.png"
                normalize_image(src,target,resolution)
                captures=[(target,None,1)]
            else:
                length=video_length(film,src,work)
                count=min(25,max(1,int(24*length)))
                count=1+8*((count-1)//8)
                last=max(0,float(length)-count/24)
                starts=[0.] if last<.5 else ([0.,last] if last<2 else [0.,last/2,last])
                captures=[]
                for n,start in enumerate(starts):
                    check()
                    target=data/f"ref-{index:04}-{n}.mp4"
                    scale=f"scale={resolution}:{resolution}:force_original_aspect_ratio=decrease,pad={resolution}:{resolution}:(ow-iw)/2:(oh-ih)/2"
                    run([film.encoder,"-nostdin","-v","error","-xerror","-ss",f"{start:.6f}",*film.input_options(src),"-i",src,
                         "-map","0:v:0","-an","-vf","fps=24,"+scale+",setsar=1,format=yuv420p","-frames:v",str(count),
                         "-c:v","libx264","-crf","14","-threads","2","-map_metadata","-1",target],work,100,
                        "A character motion window could not be decoded.")
                    captures.append((target,start,count))
            for path,seconds,frames in captures:
                path.with_suffix(".txt").write_text(item["caption"],encoding="utf8")
                entry={"file":path.name,"frames":frames,"sha256":hashlib.sha256(path.read_bytes()).hexdigest()}
                if seconds is not None:
                    entry["sourceSeconds"]=round(seconds,6)
                row["frames"].append(entry)
                samples.append({"file":path.name,"caption":item["caption"],"frames":frames})
            manifest.append(row)
        finally:
            src.unlink(missing_ok=True)
    return samples,manifest
