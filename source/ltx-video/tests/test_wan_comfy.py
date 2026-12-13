import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
import wan_runner


class WanComfyTest(unittest.TestCase):
    def test_workflow_preserves_requested_duration_with_latent_padding(self):
        graph = wan_runner.workflow('A dancer', 352, 640, 30)
        self.assertEqual(graph['5']['inputs']['text'], 'A dancer')
        self.assertEqual(graph['15']['class_type'], 'WanAnimateToVideo')
        self.assertEqual(graph['15']['inputs']['length'], 33)
        self.assertNotIn('background_video', graph['15']['inputs'])
        self.assertEqual(graph['19']['inputs']['length'], 30)
        self.assertEqual(graph['20']['inputs']['fps'], 15.0)
