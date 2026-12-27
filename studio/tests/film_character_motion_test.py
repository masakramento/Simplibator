"""Pinned imported motion bindings, revision integrity and selected-instance isolation."""
import copy
import io
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from animation_glb import rig_preview
from animation_library import AnimationLibrary
from director_storage import DirectorFiles
from film_character_motion import CharacterMotion
from film_character_routes import get_characters, post_characters
from film_characters import CharacterLibrary
from project_core import MediaService, WorkspaceError
from store import Store, Conflict


class MotionTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        self.a, self.b = [DirectorFiles(Store(root / k, root, seed_examples=False)) for k in ('a', 'b')]
        self.lib = CharacterLibrary(self.a)
        self.char = self.lib.create({'name': 'Target', 'trigger': 'smpTarget'})
        self.other = self.lib.create({'name': 'Untouched', 'trigger': 'smpOther'})
        self.foreign = CharacterLibrary(self.b).create({'name': 'Foreign'})
        self.motion = CharacterMotion(self.a)
        self.video = self.import_video(self.a)
        self.rig, self.clip = self.make_rig(self.a)
        self.plan_before = self.a.snapshot()

    @staticmethod
    def import_video(repo):
        # Container signature sufficient for metadata tests; this is not capture proof.
        data = b'\x00\x00\x00\x18ftypisom\x00\x00\x00\x00isommp42'
        asset = MediaService(repo.media).import_file(io.BytesIO(data), len(data), 'reference.mp4')
        return {'asset': asset['id'], 'revision': asset['revision']}

    @staticmethod
    def make_rig(repo, name='Target rig', offset=0):
        rig = {'name': name, 'mesh': False, 'skin': False, 'bones': [
            {'id': '0', 'parent': None, 'name': name, 't': [offset, 0, 0],
             'r': [0, 0, 0, 1], 's': [1, 1, 1], 'joint': True}]}
        library = AnimationLibrary(repo.store)
        result = library.register(rig, [], rig_preview(rig), 'test fixture')
        rig_id = result['rigId']
        clip = library.save({'rigId': rig_id, 'name': 'Imported walk', 'duration': 1,
                            'fps': 24, 'source': 'fixture.fbx', 'tracks': [
                                {'bone': '0', 'path': 'translation', 'times': [0, 1],
                                 'values': [[offset, 0, 0], [offset, 0, 1]]}]})
        return ({'asset': rig_id, 'revision': repo.store.read_version(rig_id)['id']},
                {'asset': clip['asset'], 'version': clip['version']})

    def prepare(self):
        result = self.motion.prepare(self.char['id'], {'revision': self.char['revision'],
                                                     'asset': self.video, 'targetRig': self.rig})
        self.char = result['character']
        return result

    def bind_payload(self, **overrides):
        return {'revision': self.char['revision'], 'motionId': self.char['motions'][-1]['id'],
                'clip': self.clip, 'toolVersion': 'Unreal 5.x (user declaration)', 'note': 'Reviewed body motion',
                **overrides}

    def test_prepare_bind_reopen_preserve_source_rig_other_character_and_project(self):
        before_char = copy.deepcopy(self.char)
        before_rig = self.a.store.read_version(self.rig['asset'])
        before_clip = self.a.store.read_version(self.clip['asset'])
        prepared = self.prepare()
        frozen = self.char['revision']
        self.assertEqual(self.char['motions'][0]['characterRevision'], before_char['revision'])
        self.assertFalse(prepared['integration']['automaticCapture'])
        self.assertEqual(prepared['rigs'][0]['revision'], self.rig['revision'])
        self.assertEqual(prepared['clips'][0]['version'], self.clip['version'])
        bound = self.motion.bind(self.char['id'], self.bind_payload())['character']
        receipt = bound['motions'][0]['binding']
        self.assertEqual(receipt['clip'], self.clip)
        self.assertFalse(receipt['toolVersionVerified'])
        self.assertEqual(receipt['verification'], 'imported-clip-only')
        self.assertEqual(self.lib.get(self.char['id'], frozen)['motions'][0]['state'], 'prepared')
        self.assertEqual(self.lib.get(before_char['id'], before_char['revision']), before_char)
        self.assertEqual(CharacterMotion(DirectorFiles(self.a.store)).read(self.char['id'])['character'], bound)
        self.assertEqual(self.lib.get(self.other['id']), self.other)
        self.assertEqual(CharacterLibrary(self.b).get(self.foreign['id']), self.foreign)
        self.assertEqual(self.a.store.read_version(self.rig['asset']), before_rig)
        self.assertEqual(self.a.store.read_version(self.clip['asset']), before_clip)
        self.assertEqual(bound['items'], before_char['items'])
        self.assertEqual(self.motion.video(self.video), bound['motions'][0]['source'])
        self.assertEqual(self.a.snapshot(), self.plan_before)
        with self.assertRaises(Conflict):
            self.motion.bind(self.char['id'], self.bind_payload(revision=bound['revision']))

    def test_stale_character_wrong_character_and_foreign_project_are_rejected(self):
        stale = self.char['revision']
        self.prepare()
        with self.assertRaises(Conflict):
            self.motion.bind(self.char['id'], self.bind_payload(revision=stale))
        with self.assertRaises(WorkspaceError):
            self.motion.bind(self.other['id'], self.bind_payload(revision=self.other['revision']))
        with self.assertRaises(WorkspaceError):
            CharacterMotion(self.b).bind(self.char['id'], self.bind_payload())
        foreign_source = self.import_video(self.b)
        with self.assertRaises(ValueError):
            self.motion.prepare(self.char['id'], {'revision': self.char['revision'],
                                                 'asset': foreign_source, 'targetRig': self.rig})
        foreign_rig, foreign_clip = self.make_rig(self.b)
        with self.assertRaises(ValueError):
            self.motion.prepare(self.char['id'], {'revision': self.char['revision'],
                                                 'asset': self.video, 'targetRig': foreign_rig})
        with self.assertRaises(ValueError):
            self.motion.bind(self.char['id'], self.bind_payload(clip=foreign_clip))
        self.assertEqual(self.lib.get(self.char['id'])['revision'], self.char['revision'])

    def test_bad_reference_or_missing_tool_declaration_leaves_sheet_unchanged(self):
        for source in (None, {}, {**self.video, 'path': 'C:/foreign.mp4'},
                       {**self.video, 'revision': '../foreign'}):
            with self.assertRaises(WorkspaceError):
                self.motion.prepare(self.char['id'], {'revision': self.char['revision'],
                                                     'asset': source, 'targetRig': self.rig})
            self.assertEqual(self.lib.get(self.char['id']), self.char)
        self.prepare()
        for declared in (None, '', '  '):
            with self.assertRaises(WorkspaceError):
                self.motion.bind(self.char['id'], self.bind_payload(toolVersion=declared))
            self.assertEqual(self.lib.get(self.char['id']), self.char)

    def test_modified_source_bytes_or_rig_model_do_not_bind(self):
        self.prepare()
        path = self.a.path(self.char['motions'][0]['source']['url'])
        original = path.read_bytes()
        path.write_bytes(original[:-1] + b'X')
        with self.assertRaises(WorkspaceError):
            self.motion.bind(self.char['id'], self.bind_payload())
        path.write_bytes(original)
        rig_model = self.a.path(self.char['motions'][0]['targetRig']['modelUrl'])
        rig_model.write_bytes(rig_model.read_bytes() + b'X')
        with self.assertRaises(WorkspaceError):
            self.motion.bind(self.char['id'], self.bind_payload())
        self.assertEqual(self.lib.get(self.char['id'])['revision'], self.char['revision'])

    def test_rig_revision_change_wrong_rig_wrong_clip_version_and_empty_tracks(self):
        self.prepare()
        _, wrong_clip = self.make_rig(self.a, 'Another rig', 2)
        with self.assertRaises(WorkspaceError):
            self.motion.bind(self.char['id'], self.bind_payload(clip=wrong_clip))
        with self.assertRaises(ValueError):
            self.motion.bind(self.char['id'], self.bind_payload(clip={**self.clip, 'version': wrong_clip['version']}))
        empty = AnimationLibrary(self.a.store).save({'rigId': self.rig['asset'], 'name': 'Empty', 'duration': 1, 'tracks': []})
        with self.assertRaises(WorkspaceError):
            self.motion.bind(self.char['id'], self.bind_payload(clip={'asset': empty['asset'], 'version': empty['version']}))
        rig = self.a.store.read_version(self.rig['asset'])['skeleton3d']
        self.a.store.save_resource('skeleton3d', self.rig['asset'], self.rig['revision'], {**rig, 'name': 'Changed'})
        with self.assertRaises(Conflict):
            self.motion.bind(self.char['id'], self.bind_payload())
        self.assertEqual(self.lib.get(self.char['id'])['revision'], self.char['revision'])

    def test_historical_clip_is_pinned_and_routes_match_selected_character(self):
        director = SimpleNamespace(repo=self.a)
        with self.assertRaises(WorkspaceError):
            post_characters(director, '/' + self.char['id'] + '/motion/prepare',
                            {'characterId': self.other['id']})
        self.char = post_characters(director, '/' + self.char['id'] + '/motion/prepare',
                                   {'revision': self.char['revision'], 'asset': self.video,
                                    'targetRig': self.rig})['character']
        library = AnimationLibrary(self.a.store)
        previous = library.read(self.clip['asset'])['clip']
        library.save({**previous, 'name': 'New version'}, self.clip['asset'], self.clip['version'])
        result = post_characters(director, '/' + self.char['id'] + '/motion/bind', self.bind_payload())
        self.assertEqual(result['character']['motions'][0]['binding']['name'], 'Imported walk')
        self.assertEqual(get_characters(director, '/' + self.char['id'] + '/motion')['character'], result['character'])


if __name__ == '__main__':
    unittest.main()
