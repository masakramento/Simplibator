"""Private delivery package validation using disposable files and no network or owner vault."""
from base64 import b64decode
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
try:
    from telegram_delivery import validate
finally:
    sys.path.pop(0)


PNG = b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")


def archive(*entries):
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as package:
        for name, data in entries:
            package.writestr(name, data)
    return buffer.getvalue()


class FinalDeliveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="studio-final-")
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve() / "delivery"
        self.folder.mkdir()
        self.photo = self.item("final.png", PNG)

    def item(self, name, data):
        (self.folder / name).write_bytes(data)
        return dict(file=name, title=Path(name).stem, kind="document",
                    exportId=sha256(name.encode()).hexdigest()[:32], sha256=sha256(data).hexdigest())

    def manifest(self, *items):
        return dict(project="a" * 32, final=True, totalSeconds=120,
                    videoGenerationSeconds=60, items=list(items) or [self.photo])

    def reject(self, manifest):
        with self.assertRaises(ValueError):
            validate(self.folder, manifest)

    def test_only_declared_files_are_mapped_to_queue_items(self):
        self.item("private.txt", b"unrelated notes")
        for items in ([self.photo], [self.photo, self.item("song.srt", b"1\n00:00:00,000 --> 00:00:01,000\nMusic\n")]):
            rows = validate(self.folder, self.manifest(*items))
            self.assertEqual(len(rows), len(items))
            for row, item in zip(rows, items):
                self.assertEqual(Path(row["path"]), self.folder / item["file"])
                self.assertEqual(row["export_id"], item["exportId"])
                self.assertEqual((row["total_seconds"], row["video_seconds"]), (120, 60))
                for field in ("title", "kind", "sha256"):
                    self.assertEqual(row[field], item[field])

    def test_requires_an_explicit_final_package_and_project(self):
        for key in ("final", "project", "items"):
            manifest = self.manifest()
            del manifest[key]
            self.reject(manifest)
        for value in (False, None, "true", 1):
            self.reject(self.manifest() | {"final": value})
        for value in ("", "b" * 31, "../elsewhere", "x" * 32):
            self.reject(self.manifest() | {"project": value})
        self.reject(self.manifest() | {"items": []})

    def test_manifest_cannot_choose_recipient_or_supply_an_alternate_source(self):
        self.reject(self.manifest() | {"chat_id": 12345})
        self.reject(self.manifest(self.photo | {"path": "original.png"}))
        self.reject(self.manifest(self.photo | {"recipient": "public"}))

    def test_invalid_clocks(self):
        for field in ("totalSeconds", "videoGenerationSeconds"):
            for value in (True, -1, 10**12 + 1, "60", float("inf"), float("nan")):
                with self.subTest(field=field, value=value):
                    self.reject(self.manifest() | {field: value})

    def test_valid_unknown_and_fractional_clocks_are_preserved(self):
        manifest = self.manifest() | {"totalSeconds": 7.25, "videoGenerationSeconds": None}
        row, = validate(self.folder, manifest)
        self.assertEqual(row["total_seconds"], 7.25)
        self.assertIsNone(row["video_seconds"])

    def test_invalid_export_id_and_title(self):
        for field, values in (("exportId", ("", "a/b", "x" * 161)), ("title", (" ", "x" * 181))):
            for value in values:
                self.reject(self.manifest(self.photo | {field: value}))

    def test_duplicate_export_or_digest_rejects_the_whole_package(self):
        other = self.item("other.txt", b"Different material")
        self.reject(self.manifest(self.photo, other | {"exportId": self.photo["exportId"]}))
        self.reject(self.manifest(self.photo, self.item("second.png", PNG)))

    def test_digest_required_and_verified_against_every_material(self):
        missing = dict(self.photo)
        del missing["sha256"]
        self.reject(self.manifest(missing))
        for digest in ("", "a" * 63, "g" * 64, self.photo["sha256"].upper(), "0" * 64):
            self.reject(self.manifest(self.photo | {"sha256": digest}))
        other = self.item("other.txt", b"Approved version")
        (self.folder / other["file"]).write_bytes(b"Changed version")
        self.reject(self.manifest(self.photo, other))

    def test_only_flat_existing_files_in_the_selected_folder(self):
        (self.folder.parent / "outside.png").write_bytes(PNG)
        nested = self.folder / "nested"
        nested.mkdir()
        (nested / "final.png").write_bytes(PNG)
        (self.folder / "directory.png").mkdir()
        for value in ("missing.png", "directory.png", "../outside.png", r"..\outside.png",
                      "nested/final.png", r"nested\final.png", str(self.folder / "final.png"),
                      str(self.folder.parent / "outside.png")):
            with self.subTest(file=value):
                self.reject(self.manifest(self.photo | {"file": value}))

    def test_rejects_hard_link_to_other_project(self):
        outside = self.folder.parent / "private.png"
        outside.write_bytes(PNG)
        (self.folder / "link.png").hardlink_to(outside)
        self.reject(self.manifest(self.photo | {"file": "link.png"}))

    def test_rejects_symbolic_link(self):
        link = self.folder / "link.png"
        manifest = self.manifest(self.photo | {"file": link.name})
        try:
            link.symlink_to(self.folder / "final.png")
        except OSError as exc:
            if getattr(exc, "winerror", None) != 1314:
                raise
            # Windows may withhold SeCreateSymbolicLinkPrivilege. Exercise the
            # guard with the actual file and a simulated link attribute instead.
            link.write_bytes(PNG)
            with patch.object(Path, "is_symlink", autospec=True, side_effect=lambda path: path == link):
                self.reject(manifest)
        else:
            self.reject(manifest)

    def test_kind_and_image_header_must_match(self):
        for kind in ("video", "audio", "photo"):
            self.reject(self.manifest(self.photo | {"kind": kind}))
        for name, content in (("bad.png", b"not a PNG"), ("wrong.jpeg", PNG), ("wrong.webp", PNG),
                              ("data.sqlite3", PNG), ("payload.exe", PNG)):
            self.reject(self.manifest(self.item(name, content)))

    def test_binary_or_empty_contents_cannot_be_passed_as_text(self):
        for data in (b"", b"text\x00data", b"\xff\xff"):
            self.reject(self.manifest(self.item("notes.txt", data)))

    def test_validate_media_headers_before_registering_package(self):
        for suffix, kind, expected in ((".mp3", "audio", b"ID3"), (".m4a", "audio", b"1234ftypM4A 1234"),
                                       (".mp4", "video", b"1234ftypisom1234"), (".flac", "audio", b"fLaC"),
                                       (".wav", "audio", b"RIFF1234WAVE")):
            with self.subTest(suffix=suffix):
                name = "song" + suffix
                self.reject(self.manifest(self.photo, self.item(name, PNG) | {"kind": kind}))
                item = self.item(name, expected) | {"kind": kind}
                self.assertEqual(validate(self.folder, self.manifest(item))[0]["kind"], kind)

    def test_accepts_flat_image_archive(self):
        images = self.item("stills.zip", archive(("01 - cover.png", PNG), ("02 - shot.png", PNG)))
        rows = validate(self.folder, self.manifest(images))
        self.assertEqual([row["sha256"] for row in rows], [images["sha256"]])

    def test_rejects_archives_with_unsafe_member_names(self):
        for name in ("../escape.png", r"..\escape.png", "/root.png", r"C:\drive.png",
                     "nested/picture.png", r"nested\picture.png", "stream:other.png", "NUL.png", "LPT1.png"):
            with self.subTest(name=name):
                self.reject(self.manifest(self.item("images.zip", archive(("safe.png", PNG), (name, PNG)))))

    def test_rejects_link_in_archive(self):
        link = zipfile.ZipInfo("link.png")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        self.reject(self.manifest(self.item("images.zip", archive((link, PNG)))))

    def test_rejects_case_collisions_in_an_archive(self):
        images = archive(("photo.png", PNG), ("PHOTO.PNG", PNG))
        self.reject(self.manifest(self.item("images.zip", images)))

    def test_rejects_broken_empty_mixed_or_disguised_archives(self):
        for data in (b"not a ZIP", archive(), archive(("safe.png", PNG), ("notes.txt", b"private")),
                     archive(("wrong.jpg", PNG)), archive(("fake.png", b"not an image"))):
            self.reject(self.manifest(self.item("images.zip", data)))


if __name__ == "__main__":
    unittest.main()
