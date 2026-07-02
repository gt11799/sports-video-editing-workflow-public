import unittest

from highlight_selector import (
    AnalysisConfig,
    CandidatePoint,
    build_candidates,
    merge_segments,
)


class HighlightSelectorLogicTest(unittest.TestCase):
    def test_merges_segments_when_gap_is_under_threshold(self):
        segments = [
            {"start": 10.0, "end": 15.0, "score": 1.2, "reason": ["motion"]},
            {"start": 18.0, "end": 20.0, "score": 2.4, "reason": ["audio"]},
            {"start": 30.0, "end": 32.0, "score": 1.0, "reason": ["duration"]},
        ]

        merged = merge_segments(segments, max_gap=5.0)

        self.assertEqual(len(merged), 2)
        self.assertEqual(merged[0]["start"], 10.0)
        self.assertEqual(merged[0]["end"], 20.0)
        self.assertAlmostEqual(merged[0]["score"], 2.4)
        self.assertIn("motion", merged[0]["reason"])
        self.assertIn("audio", merged[0]["reason"])

    def test_build_candidates_expands_edges_and_keeps_high_recall(self):
        cfg = AnalysisConfig(
            sample_interval=0.5,
            pre_roll=3.0,
            post_roll=3.0,
            merge_gap=5.0,
            min_candidate_duration=1.0,
            motion_percentile=70.0,
            audio_percentile=70.0,
            min_motion_norm=0.0,
            min_audio_norm=0.0,
            score_threshold=0.65,
            motion_weight=0.5,
            audio_weight=0.3,
            duration_weight=0.2,
            max_preview_candidates=50,
        )
        points = [
            CandidatePoint(t=0.0, motion=0.1, audio=0.1),
            CandidatePoint(t=0.5, motion=0.9, audio=0.2),
            CandidatePoint(t=1.0, motion=0.8, audio=0.9),
            CandidatePoint(t=1.5, motion=0.2, audio=0.2),
            CandidatePoint(t=6.0, motion=0.95, audio=0.1),
            CandidatePoint(t=6.5, motion=0.9, audio=0.8),
            CandidatePoint(t=7.0, motion=0.1, audio=0.1),
        ]

        candidates = build_candidates(points, duration=20.0, cfg=cfg)

        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["start"], 0.0)
        self.assertEqual(candidates[0]["end"], 10.5)
        self.assertGreater(candidates[0]["score"], 0.65)
        self.assertTrue(candidates[0]["reason"])


if __name__ == "__main__":
    unittest.main()
