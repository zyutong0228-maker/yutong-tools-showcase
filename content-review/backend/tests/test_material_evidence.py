import json
import unittest
from pathlib import Path

from material_evidence import evaluate_material_evidence, parse_content_sections


FIXTURE_PATH = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "material_evidence_cases.json"


class MaterialEvidenceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))

    def test_shared_material_cases(self):
        for case in self.fixture["cases"]:
            with self.subTest(case=case["id"]):
                result = evaluate_material_evidence(case["note"], case["source_evidence"])
                expected = case["expected"]
                self.assertEqual(result["materialLevel"], expected["materialLevel"])
                self.assertEqual(result["hasEffectiveBody"], expected["hasEffectiveBody"])
                self.assertEqual(result["allowedCapabilities"]["bodyStructure"], expected["bodyStructure"])
                self.assertEqual(result["allowedCapabilities"]["coverVisual"], expected["coverVisual"])
                self.assertEqual(
                    result["bodyOcrState"] in {"not_started", "partial"},
                    expected["ocrPending"],
                )
                self.assertEqual(
                    (result["bodySource"], result["coverState"]),
                    (expected["bodySource"], expected["coverState"]),
                )
                self.assertFalse(result["allowedCapabilities"]["causalAttribution"])

    def test_parser_keeps_sources_separate(self):
        parsed = parse_content_sections(
            "【话题标签】\n#数学\n\n【封面 OCR】\n提分清单\n\n【采集状态】\n已采集"
        )
        self.assertEqual(parsed["hashtags"], "#数学")
        self.assertEqual(parsed["coverOcr"], "提分清单")
        self.assertEqual(parsed["collectionStatus"], "已采集")
        self.assertEqual(parsed["effectiveBodyText"], "")

    def test_capability_object_is_complete(self):
        result = evaluate_material_evidence({}, {})
        self.assertEqual(
            set(result["allowedCapabilities"]),
            {
                "dataFacts", "titleTextObservation", "bodyTheme", "bodyStructure",
                "bodyOpening", "bodyEnding", "bodyCta", "coverVisual", "imageText",
                "jointContentAnalysis", "causalAttribution",
            },
        )


if __name__ == "__main__":
    unittest.main()
