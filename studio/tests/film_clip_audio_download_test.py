"""Rootless offline fixtures for public CDN range retries, corruption and scoped destinations."""
from io import BytesIO
from pathlib import Path
import hashlib
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase,main

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from film_clip_audio_download import download_weights
from project_core import WorkspaceError


class Response(BytesIO):
    def __init__(self,data,first,last,total):
        super().__init__(data)
        self.status=206
        self.headers={"Content-Range":f"bytes {first}-{last}/{total}"}


class ResumeModels(TestCase):
    def test_cached_ranges_resume_verify_whole_file_and_report_real_bytes(self):
        data=b"Studio verified audio"*200
        item={"url":"https://huggingface.co/example/repo/resolve/abc/weights.bin","sha256":hashlib.sha256(data).hexdigest(),"bytes":len(data)}
        class Client:
            def __init__(self):
                self.ranges=[]
            def open(self,req,timeout):
                first,last=map(int,req.get_header("Range").removeprefix("bytes=").split("-"))
                self.ranges.append((first,last))
                return Response(data[first:last+1],first,last,len(data))
        with TemporaryDirectory() as tmp:
            root=Path(tmp);cache=root/"cache";folder=cache/item["sha256"]
            folder.mkdir(parents=True)
            (folder/"00000.part").write_bytes(data[:1024])
            (folder/"00001.part").write_bytes(data[1024:1124])
            client=Client();counts=[]
            download_weights(item,root/"model",cache,lambda done,total:counts.append((done,total)),client=lambda:client,chunk_size=1024)
            self.assertEqual((root/"model").read_bytes(),data)
            self.assertFalse(any(first<1124 for first,_ in client.ranges))
            self.assertEqual(counts[-1],(len(data),len(data)))
            self.assertFalse(folder.exists())

    def test_failed_hash_cannot_publish_and_foreign_destination_remains(self):
        data=b"abc"*20
        item={"url":"https://huggingface.co/example/repo/resolve/abc/weights.bin","sha256":"1"*64,"bytes":len(data)}
        class Client:
            def open(self,req,timeout):
                return Response(data,0,len(data)-1,len(data))
        with TemporaryDirectory() as tmp:
            root=Path(tmp);dst=root/"model"
            with self.assertRaisesRegex(WorkspaceError,"failed verification"):
                download_weights(item,dst,root/"cache",client=Client)
            self.assertFalse(dst.exists())
            dst.write_bytes(b"other take")
            with self.assertRaises(FileExistsError):
                download_weights(item,dst,root/"cache",client=Client)
            self.assertEqual(dst.read_bytes(),b"other take")
            with self.assertRaises(WorkspaceError):
                download_weights({**item,"url":"http://other.example/model"},root/"bad",root/"cache",client=Client)


if __name__=="__main__":
    main()
