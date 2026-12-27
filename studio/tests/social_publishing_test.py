"""Project selection, atomic authorization, restart and upload checkpoints."""

import hashlib
from io import BytesIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from project_core import MediaService, WorkspaceError
from film_core import Cut, Scene
from film_storage import FilmFiles
from project_storage import ProjectMedia, LocalWorkspaces
from social_dispatch import Dispatch, job_lock, locked_folder
from social_publishing import Publishing
from social_queue import PublicationQueue, capture_export
from social_sources import SocialVideos, encoding, source_file
from store import Conflict, Store


MP4 = b"\0\0\0\x18ftypisom" + b"A" * 80
YOUTUBE = {"id":"first","provider":"youtube","externalId":"channel-1","displayName":"Test channel"}
TIKTOK = {"id":"second","provider":"tiktok","externalId":"creator-1","displayName":"Test creator"}
POLICY = dict(privacyOptions=["SELF_ONLY"], commentDisabled=False, duetDisabled=True,
              stitchDisabled=False, maxDurationSeconds=600, nickname="Test", username="test")

class Accounts:
    def list(self):
        return [YOUTUBE,TIKTOK]

    def credential(self, uid, provider):
        a = next(a for a in self.list() if a["id"]==uid and a["provider"]==provider)
        return {**a,"accessToken":"test-token"}


class PublishingTests(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.ws = LocalWorkspaces(Store(root/"legacy",root,seed_examples=False),root/"work",root)
        self.project = self.ws.create("Film A","film")
        _, self.store = self.ws.open(self.project.id)
        self.accts = Accounts()
        self.worker = Mock()
        self.videos = SocialVideos(self.project,self.store,lambda:None)
        self.policy = Mock(return_value=POLICY)
        self.service = Publishing(self.project,self.store,self.videos,self.accts,self.worker,self.policy)
        self.file = MediaService(ProjectMedia(self.store)).import_file(BytesIO(MP4),len(MP4),"My shot.mp4")
        self.src = self.videos.catalog()[0]
        self.target = {"account":"first","externalId":"channel-1","provider":"youtube","visibility":"unlisted","madeForKids":False}
        self.body = dict(source={"key":self.src["key"]},targets=[self.target],title="My shot",description="",
                         aiGenerated=True,confirmed=True)
        self.revision = uuid4().hex

    def save_cut(self):
        FilmFiles(self.store,None,None).save(Cut(scenes=(Scene("test", self.file["id"],0,96,"",""),)),None)
        return next(row for row in self.videos.catalog() if row["future"])

    def export(self, source):
        uid = uuid4().hex
        receipt = {"id":uid,"revision":source["revision"],"url":f"/media/{uid}/film.mp4","bytes":len(MP4),
                   "sha256":hashlib.sha256(MP4).hexdigest(),"seconds":4}
        with self.store.connection() as con:
            con.execute("BEGIN IMMEDIATE")
            capture_export(con,"edit",receipt,"Film A")
            directory = self.store.media/uid
            directory.mkdir()
            (directory/"film.mp4").write_bytes(MP4)
        return receipt

    def test_no_approval_or_wrong_account_cannot_arm_or_send(self):
        for body in [self.body|{"confirmed":False}, self.body|{"targets":[]},
                     self.body|{"targets":[self.target|{"externalId":"different"}]},
                     self.body|{"targets":[self.target|{"madeForKids":None}]}]:
            with self.assertRaises(WorkspaceError):
                self.service.submit(body)
        self.assertEqual(self.service.queue.history(), [])
        self.worker.watch.assert_not_called()
        self.policy.assert_not_called()

    def test_duplicate_submit_and_conflicting_new_metadata(self):
        r = self.service.submit(self.body)
        self.assertEqual(r["ids"],self.service.submit(self.body)["ids"])
        self.assertEqual(len(r["jobs"]),1)
        with self.assertRaises(Conflict):
            self.service.submit(self.body|{"title":"Other title"})
        with self.store.connection() as con:
            row=con.execute("SELECT digest,settings FROM social_jobs").fetchone()
        self.assertEqual(row[0],hashlib.sha256(MP4).hexdigest())
        self.assertFalse(json.loads(row[1])["madeForKids"])

    def test_existing_source_digest_or_other_projects_files_are_rejected(self):
        other = self.ws.create("B","game")
        _, b = self.ws.open(other.id)
        videos = SocialVideos(other,b,lambda:None)
        with self.assertRaises(WorkspaceError):
            videos.choose({"key":self.src["key"]})
        with self.assertRaises(WorkspaceError):
            source_file(b,self.src["url"])
        source_file(self.store,self.src["url"]).write_bytes(MP4 + b"more")
        with self.assertRaises(WorkspaceError):
            self.service.submit(self.body)
        self.assertEqual(PublicationQueue(b).history(),[])

    def test_film_revision_releases_only_approved_destinations_and_deduplicates_ready(self):
        src = self.save_cut()
        armed = self.service.submit(self.body|{"source":src})
        self.assertEqual(armed["jobs"][0]["status"],"armed")
        self.export(src|{"revision":uuid4().hex})
        self.assertEqual(self.service.queue.due(),[])
        self.export(src)
        self.export(src)
        self.assertEqual(self.service.queue.due(),armed["ids"])
        self.assertEqual(self.service.submit(self.body)["ids"],armed["ids"])

    def test_plan_change_cancellation_and_cached_export(self):
        src = self.save_cut()
        job = self.service.submit(self.body|{"source":src})["ids"][0]
        self.service.write("/cancel",{"id":job})
        self.export(src)
        self.assertEqual(self.service.queue.history()[0]["status"],"canceled")
        job=self.service.submit(self.body|{"source":src})["ids"][0]
        with self.store.connection() as con:
            con.execute("UPDATE assets SET current=NULL WHERE category='filmCut'")
        self.assertEqual(self.service.queue.due(),[])
        self.assertEqual(self.service.queue.history()[0]["status"],"expired")

    def test_tiktok_requires_ready_video_and_offered_privacy_and_interactions(self):
        tt = {"account":"second","provider":"tiktok","externalId":"creator-1","visibility":"SELF_ONLY",
              "tiktok":{"mode":"direct","consent":True,"musicConsent":True}}
        future=self.save_cut()
        for source,target in [(future,tt),(self.src,tt|{"visibility":"PUBLIC_TO_EVERYONE"}),
                              (self.src,tt|{"tiktok":{**tt["tiktok"],"allowDuet":True}})]:
            with self.assertRaises(WorkspaceError):
                self.service.submit(self.body|{"source":source,"targets":[target]})
        self.assertEqual(self.service.queue.history(),[])
        self.assertEqual(len(self.service.submit(self.body|{"targets":[self.target,tt]})["ids"]),2)

    def test_earlier_export_cannot_be_published_by_omitting_the_seen_export(self):
        src = self.save_cut()
        with TemporaryDirectory(dir=self.store.root) as tmp:
            output = Path(tmp) / "export"
            output.mkdir()
            (output / "film.mp4").write_bytes(MP4)
            uid = uuid4().hex
            receipt = {"revision":src["revision"],"id":uid,"url":f"/media/{uid}/film.mp4","seconds":4,
                       "bytes":len(MP4),"sha256":hashlib.sha256(MP4).hexdigest()}
            FilmFiles(self.store,None,None).publish(output,receipt)
        with self.assertRaises(WorkspaceError):
            self.service.submit(self.body|{"source":src})
        self.assertEqual(self.service.queue.history(),[])
        current=next(x for x in self.videos.catalog() if x["future"])
        self.assertEqual(current["seenExport"],uid)
        self.assertEqual(self.service.submit(self.body|{"source":current})["jobs"][0]["status"],"armed")

    def test_selected_video_exceeding_creator_duration_never_enters_the_queue(self):
        self.service.inspect = lambda _: {"durationSeconds":601}
        target={"account":"second","provider":"tiktok","externalId":"creator-1","visibility":"SELF_ONLY",
                "tiktok":{"mode":"direct","consent":True,"musicConsent":True}}
        with self.assertRaisesRegex(WorkspaceError,"duration"):
            self.service.submit(self.body|{"targets":[target]})
        self.assertEqual(self.service.queue.history(),[])

    def test_checkpoint_restarts_without_repeat_and_keeps_capability_out_of_dto(self):
        job = self.service.submit(self.body)["ids"][0]
        calls=[]
        class TestError(ValueError):
            pass
        def step(provider, aid, token, path, settings, state, checkpoint):
            self.assertEqual((provider,aid,token),("youtube","channel-1","test-token"))
            self.assertEqual(path.read_bytes(),MP4)
            calls.append(dict(state))
            if not state:
                checkpoint({"upload":"private-session-capability"})
                return {"status":"pending","state":{"upload":"private-session-capability"}}
            return {"status":"published","state":{"complete":True},"remoteId":"remote-video","actualVisibility":"private"}
        def runner():
            d=Dispatch(self.ws,None,lambda scope:self.accts,step,TestError,
                       lambda b,p:b[::-1],lambda b,p:b[::-1])
            d.media.prepare=lambda store,source,folder,existing,provider: (
                source_file(store,source["url"]), dict(durationSeconds=4,width=400,height=720,fps=24))
            d.recover()
            return d
        runner().tick()
        first = self.service.queue.history()[0]
        self.assertEqual(first["status"],"processing")
        self.assertNotIn("private-session",str(first))
        with self.store.connection() as con:
            raw=con.execute("SELECT checkpoint FROM social_jobs WHERE id=?",(job,)).fetchone()[0]
        self.assertNotIn(b"private-session",raw)
        self.service.write("/pause",{"id":job})
        runner().tick()
        self.assertEqual(len(calls),1)
        self.service.write("/retry",{"id":job})
        runner().tick()
        final=self.service.queue.history()[0]
        self.assertEqual((final["status"],final["remoteId"],final["actualVisibility"]),("published","remote-video","private"))
        runner().tick()
        self.assertEqual(calls,[{},{"upload":"private-session-capability"}])

    def test_running_lease_excludes_a_second_worker(self):
        job = self.service.submit(self.body)["ids"][0]
        _, marker = locked_folder(self.store,job)
        with job_lock(marker) as first, job_lock(marker) as second:
            self.assertTrue(first)
            self.assertFalse(second)

    def test_uncertain_post_requires_platform_check_and_fresh_authorization(self):
        first = self.service.submit(self.body)["ids"][0]
        self.service.queue.finish(first,"uncertain",receipt="fixture-receipt")
        self.assertEqual(self.service.submit(self.body)["ids"],[first])
        with self.assertRaises(WorkspaceError):
            self.service.write("/absent",{"id":first})
        self.service.write("/absent",{"id":first,"checkedOnPlatform":True})
        self.assertEqual(self.service.queue.due(),[])
        second = self.service.submit(self.body)["ids"][0]
        self.assertNotEqual(first,second)
        self.service.queue.finish(second,"uncertain",receipt="fixture-second")
        self.service.write("/found",{"id":second,"checkedOnPlatform":True})
        self.assertEqual(self.service.submit(self.body)["ids"],[second])
        self.assertEqual(self.service.queue.due(),[])

    def test_format_conversion_preserves_all_video_content(self):
        info=dict(width=576,height=320,fps=24,durationSeconds=4)
        self.assertIsNone(encoding(info,"youtube",True,1000))
        self.assertIn("scale=648:360",encoding(info,"tiktok",True,1000))
        self.assertIn("copy",encoding(info,"instagram",True,1000))
