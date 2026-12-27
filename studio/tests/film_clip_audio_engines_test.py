"""Offline engine selection, graphed evidence and fail-closed native VAD boundaries."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from film_clip_audio_engine import PARAKEET, VAD, WHISPER, descriptor, manifest
from film_clip_audio_irish import recognize_irish
from film_clip_audio_vad import parse_vad
from film_clip_transcript import IRISH, engine_for
from film_languages import LANGUAGES
from project_core import WorkspaceError


class LocalTranscriptEngineTests(TestCase):
    def test_explicit_and_automatic_coverage_of_the_film_language_catalog(self):
        self.assertEqual(len(LANGUAGES),25)
        for code in [*LANGUAGES,"auto"]:
            self.assertEqual(engine_for(code),IRISH if code=="ga" else PARAKEET if code=="mt" else WHISPER)
            choices=(IRISH,) if code=="ga" else (PARAKEET,WHISPER)
            for model in choices:
                self.assertEqual(engine_for(code,model),model)
            with self.assertRaises(WorkspaceError):
                engine_for(code,WHISPER if code=="ga" else IRISH)
        for novel in ([],{},False,"network-asr"):
            with self.assertRaises(WorkspaceError):
                engine_for("mt",novel)

    def test_native_centiseconds_become_source_milliseconds_and_malformed_reports_fail(self):
        raw=b"Detected 2 speech segments:\r\nSpeech segment 0: start = 5.00, end = 48.0\r\nSpeech segment 1: start = 47.00, end = 120.00"
        self.assertEqual(parse_vad(raw,900),[(50,480),(480,900)])
        self.assertEqual(parse_vad(b"Detected 0 speech segments:\n",900),[])
        for bad in (raw.replace(b"2 speech",b"1 speech"),raw.replace(b"segment 0:",b"segment 1:"),b""):
            with self.assertRaises(ValueError):
                parse_vad(bad,900)

    def test_irish_preserves_a_vad_receipt_and_skips_acoustic_decoder_when_instrumental(self):
        trace=([],"a"*64,{"exitCode":0,"peakRssBytesSampled":256,"cpuSecondsSampled":1,"wallSeconds":.4})
        with TemporaryDirectory() as folder,patch("film_clip_audio_irish.irish_status",return_value={"installed":True}), \
                patch("film_clip_audio_irish.vad_root",return_value=Path(folder)), \
                patch("film_clip_audio_irish.speech_spans",return_value=trace),patch("film_clip_audio_irish.run_cpu") as worker:
            result=recognize_irish(Path(folder)/"decoded.wav",Path(folder),{"startMs":400,"endMs":3000})
        worker.assert_not_called()
        self.assertEqual(result["outcome"],"no-speech")
        self.assertEqual(result["segments"],[])
        self.assertEqual(result["$sourceEvidence"]["vadSha256"],"a"*64)
        self.assertFalse(result["$sourceEvidence"]["decoderRan"])

    def test_compact_detector_can_run_without_whisper_weights_and_authenticates_identical_members(self):
        shared=manifest(PARAKEET)
        compact=manifest(VAD)
        self.assertLess(descriptor(VAD)["downloadBytes"],11*1024**2)
        self.assertEqual({f["name"] for f in compact["files"]},{"ggml-silero-v6.2.0.bin","silero-vad-LICENSE.txt","whisper-cpp-LICENSE.txt"})
        self.assertTrue(all(f in shared["members"] for f in compact["members"]))
        self.assertFalse(any(f["name"].startswith("parakeet") for f in compact["members"]))
        self.assertEqual(descriptor(PARAKEET)["sourceModelRevision"],next(f["url"].split("/resolve/")[1].split("/")[0]
                        for f in shared["files"] if f["name"]=="NVIDIA-MODEL-CARD.md"))


if __name__=="__main__":
    main()
