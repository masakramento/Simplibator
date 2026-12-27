"""Offline Irish greedy CTC decoding. Only pinned safetensors and fixed Transformers classes are loaded."""
import json
import os
from pathlib import Path
import sys
import wave


def chunks(file,core_seconds=12,context_seconds=1):
    rate=file.getframerate()
    total=file.getnframes()
    core=core_seconds*rate
    for first in range(0,total,core):
        end=min(first+core,total)
        start=max(0,first-context_seconds*rate)
        limit=min(total,end+context_seconds*rate)
        file.setpos(start)
        yield first,end,start,file.readframes(limit-start)


def words_from_labels(labels,tokens,blank,delimiter):
    words=[]
    parts=[]
    start=end=0
    previous=None
    def flush():
        if parts:
            word="".join(parts)
            if any(c.isalpha() for c in word):
                words.append((start,end,word))
            parts.clear()
    for ms,tid in labels:
        if tid==blank:
            previous=tid
            continue
        symbol=tokens.get(tid,"")
        if tid==previous:
            if parts:
                end=ms+10
            continue
        previous=tid
        if symbol==delimiter or symbol==" " or not symbol or symbol.startswith("<"):
            flush()
            continue
        if parts and ms-end>600:
            flush()
        if not parts:
            start=max(0,ms-10)
        end=ms+10
        parts.append(symbol)
    flush()
    return words


def phrase_cues(words,source_ms):
    cues=[]
    for start,end,word in words:
        end=min(source_ms,end)
        if end<=start:
            continue
        current=cues[-1] if cues else None
        if current and start-current["endMs"]<=520 and end-current["startMs"]<=6500 and len(current["text"])+len(word)<82:
            current["endMs"]=end
            current["text"]+=" "+word
        else:
            cues.append({"startMs":start,"endMs":end,"text":word})
    return cues


def main(folder,wav,output):
    import numpy as np
    import torch
    from transformers import Wav2Vec2ForCTC, Wav2Vec2FeatureExtractor, Wav2Vec2CTCTokenizer

    torch.set_num_threads(min(4,os.cpu_count() or 1))
    torch.set_num_interop_threads(1)
    model=Wav2Vec2ForCTC.from_pretrained(folder,local_files_only=True,use_safetensors=True).cpu().eval()
    processor=Wav2Vec2FeatureExtractor.from_pretrained(folder,local_files_only=True)
    tokenizer=Wav2Vec2CTCTokenizer.from_pretrained(folder,local_files_only=True)
    tokens={idx:tokenizer.convert_ids_to_tokens(idx) for idx in range(model.config.vocab_size)}
    step,field=1,1
    for stride,kernel in zip(model.config.conv_stride,model.config.conv_kernel):
        field+=(kernel-1)*step
        step*=stride
    labels=[]
    with wave.open(str(wav),"rb") as sound, torch.inference_mode():
        if (sound.getframerate(),sound.getnchannels(),sound.getsampwidth())!=(16000,1,2):
            raise ValueError("Expected decoded 16 kHz mono.")
        length=round(sound.getnframes()/16)
        for first,end,start,data in chunks(sound):
            samples=np.frombuffer(data,dtype="<i2").astype(np.float32)/32768
            if len(samples)<field or (samples.size and np.max(np.abs(samples))<0.001):
                labels.append((round(first/16),model.config.pad_token_id))
                continue
            signal=processor(samples,sampling_rate=16000,return_tensors="pt")
            logits=model(**signal).logits[0]
            ids=logits.argmax(-1).tolist()
            for i,tid in enumerate(ids):
                center=start+i*step+field//2
                if first<=center<end:
                    labels.append((round(center/16),tid))
    words=words_from_labels(labels,tokens,model.config.pad_token_id,tokenizer.word_delimiter_token)
    cues=phrase_cues(words,length)
    with output.open("x",encoding="utf-8") as f:
        json.dump(cues,f,ensure_ascii=False)


if __name__=="__main__":
    main(*map(Path,sys.argv[1:]))

