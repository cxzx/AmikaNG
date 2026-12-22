import unittest

import amika_ng  # noqa: F401
import numpy as np

from amika_ng.selfmodel import VisionBackboneND, VisionClassifierND
from test_selfmodel_nn_toolbox import check_input_grad, check_param_grads


class VisionBackboneTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(61)

    def test_residual_backbone_shapes_and_backward(self):
        bb = VisionBackboneND(2, (4, 8), ndim=2, block="residual",
                              blocks_per_stage=(1, 2), kernel_size=3,
                              rng=self.rng)
        x = self.rng.normal(size=(1, 8, 8, 2))
        y = bb.forward(x)
        self.assertEqual(y.shape, (1, 4, 4, 8))
        dx = bb.backward(self.rng.normal(size=y.shape))
        self.assertEqual(dx.shape, x.shape)
        self.assertTrue(np.all(np.isfinite(dx)))
        self.assertGreater(bb.num_parameters(), 0)
        desc = bb.describe()
        self.assertEqual(desc["channels"], [4, 8])
        self.assertEqual(desc["block"], "residual")

    def test_residual_classifier_numeric_grads(self):
        clf = VisionClassifierND(1, 3, channels=(2,), ndim=2, block="residual",
                                 blocks_per_stage=1, kernel_size=3,
                                 rng=self.rng)
        x = self.rng.normal(size=(1, 3, 3, 1))
        logits = clf.forward(x)
        self.assertEqual(logits.shape, (1, 3))
        up = self.rng.normal(size=logits.shape)
        check_input_grad(self, clf, x, up, atol=1e-4)
        check_param_grads(self, clf, x, up, atol=1e-4)
        pred = clf.predict(x)
        self.assertEqual(pred.shape, (1,))
        self.assertIn(int(pred[0]), (0, 1, 2))

    def test_convnext_classifier_shape_and_backward(self):
        clf = VisionClassifierND(1, 2, channels=(2, 4), ndim=2,
                                 block="convnext", blocks_per_stage=1,
                                 kernel_size=3, expansion=2, rng=self.rng)
        x = self.rng.normal(size=(1, 4, 4, 1))
        logits = clf.forward(x)
        self.assertEqual(logits.shape, (1, 2))
        dx = clf.backward(self.rng.normal(size=logits.shape))
        self.assertEqual(dx.shape, x.shape)
        self.assertTrue(np.all(np.isfinite(dx)))
        self.assertGreater(clf.num_parameters(), 0)
        self.assertEqual(clf.describe()["block"], "convnext")

    def test_3d_classifier_smoke(self):
        clf = VisionClassifierND(1, 3, channels=(2,), ndim=3,
                                 block="residual", blocks_per_stage=1,
                                 kernel_size=3, rng=self.rng)
        x = self.rng.normal(size=(1, 4, 4, 4, 1))
        logits = clf.forward(x)
        self.assertEqual(logits.shape, (1, 3))
        dx = clf.backward(self.rng.normal(size=logits.shape))
        self.assertEqual(dx.shape, x.shape)
        pred = clf.predict(x)
        self.assertEqual(pred.shape, (1,))

    def test_invalid_configuration_rejected(self):
        with self.assertRaises(ValueError):
            VisionBackboneND(1, ())
        with self.assertRaises(ValueError):
            VisionBackboneND(1, (0, 4))
        with self.assertRaises(ValueError):
            VisionBackboneND(1, (4,), block="unknown")
        with self.assertRaises(ValueError):
            VisionBackboneND(1, (4,), ndim=7)
        with self.assertRaises(ValueError):
            VisionBackboneND(1, (4, 8), blocks_per_stage=(1,))
        with self.assertRaises(ValueError):
            VisionBackboneND(1, (4,), blocks_per_stage=0)
        with self.assertRaises(ValueError):
            VisionClassifierND(1, 0, channels=(2,))
        bb = VisionBackboneND(1, (2,), ndim=2, rng=self.rng)
        with self.assertRaises(ValueError):
            bb.forward(self.rng.normal(size=(1, 3, 3, 2)))
        clf = VisionClassifierND(1, 2, channels=(2,), ndim=2, rng=self.rng)
        with self.assertRaises(RuntimeError):
            clf.backward(np.ones((1, 2)))
        clf.forward(self.rng.normal(size=(1, 3, 3, 1)))
        with self.assertRaises(ValueError):
            clf.backward(np.ones((1, 3)))


if __name__ == "__main__":
    unittest.main()