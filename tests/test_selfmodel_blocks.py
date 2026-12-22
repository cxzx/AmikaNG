import unittest

import amika_ng  # noqa: F401
import numpy as np

from amika_ng.selfmodel import ResidualBlockND, ConvNeXtBlockND
from test_selfmodel_nn_toolbox import check_input_grad, check_param_grads


class VisionBlockTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(53)

    def test_residual_block_numeric_grads(self):
        block = ResidualBlockND(2, 2, ndim=2, kernel_size=3, padding=1,
                                rng=self.rng)
        x = self.rng.normal(size=(1, 3, 3, 2))
        y = block.forward(x)
        self.assertEqual(y.shape, x.shape)
        up = self.rng.normal(size=y.shape)
        check_input_grad(self, block, x, up, atol=1e-4)
        check_param_grads(self, block, x, up, atol=1e-4)

    def test_residual_projection_shortcut_numeric_grads(self):
        block = ResidualBlockND(1, 2, ndim=2, kernel_size=3, stride=2,
                                padding=1, rng=self.rng)
        x = self.rng.normal(size=(1, 3, 3, 1))
        y = block.forward(x)
        self.assertEqual(y.shape, (1, 2, 2, 2))
        up = self.rng.normal(size=y.shape)
        check_input_grad(self, block, x, up, atol=1e-4)
        check_param_grads(self, block, x, up, atol=1e-4)

    def test_residual_zero_branch_is_identity(self):
        block = ResidualBlockND(2, 2, ndim=2, kernel_size=3, padding=1,
                                rng=self.rng)
        block.conv2.W.data.fill(0.0)
        block.conv2.b.data.fill(0.0)
        x = self.rng.normal(size=(1, 3, 3, 2))
        y = block.forward(x)
        np.testing.assert_allclose(y, x, atol=1e-12)
        up = self.rng.normal(size=x.shape)
        dx = block.backward(up)
        np.testing.assert_allclose(dx, up, atol=1e-12)

    def test_residual_3d_smoke_layer_norm_relu(self):
        block = ResidualBlockND(1, 1, ndim=3, kernel_size=3, padding=1,
                                norm="layer", activation="relu", rng=self.rng)
        x = self.rng.normal(size=(1, 3, 3, 3, 1))
        y = block.forward(x)
        self.assertEqual(y.shape, x.shape)
        up = self.rng.normal(size=y.shape)
        dx = block.backward(up)
        self.assertEqual(dx.shape, x.shape)
        self.assertTrue(np.all(np.isfinite(dx)))
        self.assertTrue(np.any(np.abs(dx) > 0))

    def test_convnext_block_numeric_grads(self):
        block = ConvNeXtBlockND(2, ndim=2, kernel_size=3, expansion=2,
                                layer_scale_init=0.2, rng=self.rng)
        x = self.rng.normal(size=(1, 3, 3, 2))
        y = block.forward(x)
        self.assertEqual(y.shape, x.shape)
        up = self.rng.normal(size=y.shape)
        check_input_grad(self, block, x, up, atol=1e-4)
        check_param_grads(self, block, x, up, atol=1e-4)
        self.assertEqual(block.layer_scale.grad.shape, (2,))

    def test_convnext_3d_smoke(self):
        block = ConvNeXtBlockND(1, ndim=3, kernel_size=3, expansion=2,
                                layer_scale_init=0.1, rng=self.rng)
        x = self.rng.normal(size=(1, 2, 2, 2, 1))
        y = block.forward(x)
        self.assertEqual(y.shape, x.shape)
        dx = block.backward(self.rng.normal(size=y.shape))
        self.assertEqual(dx.shape, x.shape)
        self.assertTrue(np.all(np.isfinite(dx)))

    def test_invalid_configuration_rejected(self):
        with self.assertRaises(ValueError):
            ResidualBlockND(1, 2, ndim=7)
        with self.assertRaises(ValueError):
            ResidualBlockND(1, 2, ndim=2, norm="instance")
        with self.assertRaises(ValueError):
            ResidualBlockND(1, 2, ndim=2, activation="sigmoid")
        with self.assertRaises(ValueError):
            ResidualBlockND(1, 4, ndim=2, norm_groups=3)
        with self.assertRaises(ValueError):
            ConvNeXtBlockND(2, ndim=7)
        with self.assertRaises(ValueError):
            ConvNeXtBlockND(2, ndim=2, kernel_size=0)
        with self.assertRaises(ValueError):
            ConvNeXtBlockND(2, ndim=2, expansion=0)
        cn = ConvNeXtBlockND(2, ndim=2, kernel_size=3)
        with self.assertRaises(ValueError):
            cn.forward(self.rng.normal(size=(1, 3, 3, 3)))
        block = ResidualBlockND(1, 2, ndim=2, kernel_size=2, stride=2,
                                padding=1, rng=self.rng)
        with self.assertRaises(ValueError):
            block.forward(self.rng.normal(size=(1, 4, 4, 1)))


if __name__ == "__main__":
    unittest.main()