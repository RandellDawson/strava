import unittest
import numpy as np
from importlib.util import spec_from_file_location, module_from_spec
from pathlib import Path
spec = spec_from_file_location('analysis', Path(__file__).with_name('analyze-fitness.py'))
analysis = module_from_spec(spec)
spec.loader.exec_module(analysis)

class AnalysisTests(unittest.TestCase):
    def test_flat_running(self):
        t = np.arange(1201)
        streams = {k: {'data': v} for k,v in dict(time=t, distance=t*3,
            heartrate=np.full(len(t),145), grade_smooth=np.zeros(len(t)),
            moving=np.ones(len(t))).items()}
        rows, reason = analysis.segments(streams)
        self.assertIsNone(reason)
        self.assertEqual(len(rows),10)
        self.assertAlmostEqual(analysis.reference_estimates(rows)['145']['speed'],3)
        streams['moving']['data'][:] = 0
        self.assertEqual(analysis.segments(streams)[0], [])
    def test_missing_hr(self):
        self.assertEqual(analysis.segments({})[0], [])
    def test_models(self):
        self.assertEqual(analysis.models([])['n'],0)
        points = [(f'2026-11-{i+1:02}', 3 + .03*i) for i in range(12)]
        self.assertEqual(analysis.models(points)['models'][0]['model'],'gradual')
        points = [(f'2026-11-{i+1:02}', 3 if i<6 else 3.4) for i in range(12)]
        self.assertEqual(analysis.models(points)['models'][0]['model'],'step')

if __name__ == '__main__':
    unittest.main()
