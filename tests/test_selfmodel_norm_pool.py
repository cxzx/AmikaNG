import unittest

import amika_ng  # noqa: F401
import numpy as np

from amika_ng.selfmodel import (GroupNorm, InstanceNorm,
                                AdaptiveAvgPoolND, AdaptiveMaxPoolND, nn)
from test_selfmodel_nn_toolbox import (check_input_grad, check_param_grads,
                                       numerical_grad)


class NormPoolTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(19)

    def test_groupnorm_2d_grads(self):
        gn = GroupNorm(2, 4, eps=1e-5, affine=True)
        x = self.rng.normal(size=(2, 3, 3, 4))
        up = self.rng.normal(size=x.shape)
        check_input_grad(self, gn, x, up, atol=1e-4)
        check_param_grads(self, gn, x, up, atol=1e-4)
        self.assertEqual(gn.gamma.grad.shape, (4,))

    def test_groupnorm_4d_and_no_affine(self):
        gn = GroupNorm(2, 4, affine=False)
        x = self.rng.normal(size=(1, 2, 2, 2, 4))
        y = gn.forward(x)
        self.assertEqual(y.shape, x.shape)
        # 每组内均值应接近 0（无仿射时输出即归一化结果）
        yr = y.reshape(1, 8, 2, 2)
        np.testing.assert_allclose(yr.mean(axis=(1, 3)), 0.0, atol=1e-10)
        up = self.rng.normal(size=x.shape)
        check_input_grad(self, gn, x, up, atol=1e-4)

    def test_instancenorm_equals_groupnorm(self):
        inst = InstanceNorm(3)
        gn = GroupNorm(3, 3)
        gn.gamma.data = inst.gamma.data.copy()
        gn.beta.data = inst.beta.data.copy()
        x = self.rng.normal(size=(2, 4, 4, 3))
        np.testing.assert_allclose(inst.forward(x), gn.forward(x), atol=1e-12)
        up = self.rng.normal(size=x.shape)
        dx_i = inst.backward(up)
        dx_g = gn.backward(up)
        np.testing.assert_allclose(dx_i, dx_g, atol=1e-12)
        np.testing.assert_allclose(inst.gamma.grad, gn.gamma.grad, atol=1e-12)
        np.testing.assert_allclose(inst.beta.grad, gn.beta.grad, atol=1e-12)
        check_input_grad(self, inst, x, up, atol=1e-4)

    def test_adaptive_avg_pool_3d_grads(self):
        pool = AdaptiveAvgPoolND((2, 2, 2), ndim=3)
        x = self.rng.normal(size=(1, 3, 2, 3, 2))
        y = pool.forward(x)
        self.assertEqual(y.shape, (1, 2, 2, 2, 2))
        up = self.rng.normal(size=y.shape)
        check_input_grad(self, pool, x, up, atol=1e-4)

    def test_adaptive_max_pool_2d_grads(self):
        pool = AdaptiveMaxPoolND((2, 2), ndim=2)
        x = self.rng.normal(size=(1, 4, 4, 2))
        y = pool.forward(x)
        self.assertEqual(y.shape, (1, 2, 2, 2))
        # 与逐 bin 最大值核对
        np.testing.assert_allclose(y[0, 0, 0], x[0, :2, :2].max(axis=(0, 1)))
        up = self.rng.normal(size=y.shape)
        check_input_grad(self, pool, x, up, atol=1e-4)
        # 并列最大值时梯度均分
        pool2 = AdaptiveMaxPoolND((1, 1), ndim=2)
        x_tie = np.ones((1, 2, 2, 1))
        y_tie = pool2.forward(x_tie)
        np.testing.assert_allclose(y_tie, 1.0)
        dx_tie = pool2.backward(np.ones_like(y_tie))
        np.testing.assert_allclose(dx_tie, np.full_like(x_tie, 0.25))

    def test_adaptive_avg_pool_6d_smoke(self):
        pool = AdaptiveAvgPoolND(1, ndim=6)
        x = self.rng.normal(size=(1, 2, 2, 1, 2, 1, 2, 2))
        y = pool.forward(x)
        self.assertEqual(y.shape, (1, 1, 1, 1, 1, 1, 1, 2))
        expected = x.reshape(1, 16, 2).mean(axis=1, keepdims=True)
        np.testing.assert_allclose(y.reshape(1, 1, 2), expected, atol=1e-12)
        up = self.rng.normal(size=y.shape)
        dx = pool.backward(up)
        self.assertEqual(dx.shape, x.shape)
        np.testing.assert_allclose(dx.reshape(1, 16, 2),
                                   np.broadcast_to(up.reshape(1, 1, 2) / 16, (1, 16, 2)),
                                   atol=1e-12)

    def test_invalid_inputs_rejected(self):
        with self.assertRaises(ValueError):
            GroupNorm(3, 4)
        with self.assertRaises(ValueError):
            GroupNorm(0, 4)
        with self.assertRaises(ValueError):
            AdaptiveAvgPoolND(1, ndim=7)
        with self.assertRaises(ValueError):
            AdaptiveMaxPoolND(0, ndim=2)
        pool = AdaptiveAvgPoolND(1, ndim=2)
        with self.assertRaises(ValueError):
            pool.forward(self.rng.normal(size=(1, 4, 4)))
        gn = GroupNorm(2, 4)
        with self.assertRaises(ValueError):
            gn.forward(self.rng.normal(size=(1, 4, 4, 3)))


if __name__ == "__main__":
    unittest.main()