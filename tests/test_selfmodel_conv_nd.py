"""1-6 维卷积与 N 维池化显式前向/反向测试。"""
import unittest

import amika_ng  # noqa: F401
import numpy as np

from amika_ng.selfmodel import nn

from test_selfmodel_nn_toolbox import check_input_grad, check_param_grads


class ConvNDTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(101)

    def test_convnd_1_to_6_dims_forward_and_grad(self):
        for ndim in range(1, 7):
            conv = nn.ConvND(1, 1, kernel_size=2, ndim=ndim, stride=1, padding=0,
                             bias=True, rng=self.rng)
            x = self.rng.normal(size=(1, *([2] * ndim), 1))
            y = conv.forward(x)
            self.assertEqual(y.shape, (1, *([1] * ndim), 1), f"ndim={ndim}")
            up = self.rng.normal(size=y.shape)
            check_input_grad(self, conv, x, up, atol=1e-4)
            check_param_grads(self, conv, x, up, atol=1e-4)

    def test_conv3d_dense_stride_padding_dilation_grad(self):
        conv = nn.Conv3D(2, 2, kernel_size=(2, 2, 2), stride=(1, 2, 1),
                         padding=(1, 0, 1), dilation=(1, 1, 2),
                         bias=True, rng=self.rng)
        x = self.rng.normal(size=(1, 3, 3, 3, 2))
        y = conv.forward(x)
        self.assertEqual(y.shape, (1, 4, 1, 3, 2))
        up = self.rng.normal(size=y.shape)
        check_input_grad(self, conv, x, up, atol=1e-4)
        check_param_grads(self, conv, x, up, atol=1e-4)

    def test_conv3d_to_6d_classes(self):
        for cls, ndim in ((nn.Conv3D, 3), (nn.Conv4D, 4), (nn.Conv5D, 5), (nn.Conv6D, 6)):
            conv = cls(1, 2, kernel_size=2, stride=1, padding=0, rng=self.rng)
            self.assertEqual(conv.ndim, ndim)
            x = self.rng.normal(size=(1, *([2] * ndim), 1))
            y = conv.forward(x)
            self.assertEqual(y.shape, (1, *([1] * ndim), 2))
            up = self.rng.normal(size=y.shape)
            check_input_grad(self, conv, x, up, atol=1e-4)
            check_param_grads(self, conv, x, up, atol=1e-4)

    def test_convnd_validation(self):
        with self.assertRaises(ValueError):
            nn.ConvND(1, 1, kernel_size=2, ndim=7)
        conv = nn.Conv3D(2, 1, kernel_size=2, rng=self.rng)
        with self.assertRaises(ValueError):
            conv.forward(self.rng.normal(size=(1, 2, 2, 2, 3)))
        with self.assertRaises(ValueError):
            conv.forward(self.rng.normal(size=(1, 2, 2, 2)))
        with self.assertRaises(ValueError):
            nn.ConvND(1, 1, kernel_size=(2, 2), ndim=3)


class PoolNDTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(103)

    def test_maxpoolnd_3d_and_4d_grads(self):
        for ndim in (3, 4):
            pool = nn.MaxPoolND(kernel_size=2, stride=2, ndim=ndim)
            x = self.rng.normal(size=(1, *([4] * ndim), 2))
            y = pool.forward(x)
            self.assertEqual(y.shape, (1, *([2] * ndim), 2))
            up = self.rng.normal(size=y.shape)
            check_input_grad(self, pool, x, up, atol=1e-5)

    def test_maxpoolnd_6d_shape(self):
        pool = nn.MaxPoolND(kernel_size=2, stride=1, ndim=6)
        x = self.rng.normal(size=(1, *([2] * 6), 1))
        y = pool.forward(x)
        self.assertEqual(y.shape, (1, *([1] * 6), 1))

    def test_avgpoolnd_3d_and_4d_grads(self):
        for ndim in (3, 4):
            pool = nn.AvgPoolND(kernel_size=(2,) * ndim, stride=(1,) * ndim, ndim=ndim)
            x = self.rng.normal(size=(1, *([3] * ndim), 2))
            y = pool.forward(x)
            self.assertEqual(y.shape, (1, *([2] * ndim), 2))
            up = self.rng.normal(size=y.shape)
            check_input_grad(self, pool, x, up, atol=1e-5)

    def test_avgpoolnd_value(self):
        pool = nn.AvgPoolND(kernel_size=2, stride=2, ndim=4)
        x = np.arange(1 * 4 * 4 * 4 * 4 * 1, dtype=np.float64).reshape(1, 4, 4, 4, 4, 1)
        y = pool.forward(x)
        self.assertEqual(y.shape, (1, 2, 2, 2, 2, 1))
        self.assertAlmostEqual(float(y[0, 0, 0, 0, 0, 0]), float(x[0, :2, :2, :2, :2, 0].mean()))


class ConvTransposeNDTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(107)

    def test_convtransposend_1_to_6_dims_forward_and_grad(self):
        for ndim in range(1, 7):
            conv = nn.ConvTransposeND(1, 1, kernel_size=2, ndim=ndim, stride=1,
                                      padding=0, bias=True, rng=self.rng)
            x = self.rng.normal(size=(1, *([2] * ndim), 1))
            y = conv.forward(x)
            self.assertEqual(y.shape, (1, *([3] * ndim), 1), f"ndim={ndim}")
            up = self.rng.normal(size=y.shape)
            check_input_grad(self, conv, x, up, atol=1e-4)
            check_param_grads(self, conv, x, up, atol=1e-4)

    def test_convtranspose3d_stride_padding_output_padding_grad(self):
        conv = nn.ConvTranspose3D(2, 2, kernel_size=(2, 2, 2), stride=(2, 2, 2),
                                  padding=(1, 1, 1), output_padding=(1, 1, 1),
                                  dilation=1, bias=True, rng=self.rng)
        x = self.rng.normal(size=(1, 2, 2, 2, 2))
        y = conv.forward(x)
        self.assertEqual(y.shape, (1, 3, 3, 3, 2))
        up = self.rng.normal(size=y.shape)
        check_input_grad(self, conv, x, up, atol=1e-4)
        check_param_grads(self, conv, x, up, atol=1e-4)

    def test_convtranspose3d_dilation_grad_and_subclasses(self):
        conv = nn.ConvTranspose3D(1, 1, kernel_size=2, stride=1, padding=0,
                                  output_padding=0, dilation=2, rng=self.rng)
        x = self.rng.normal(size=(1, 2, 2, 2, 1))
        y = conv.forward(x)
        self.assertEqual(y.shape, (1, 4, 4, 4, 1))
        up = self.rng.normal(size=y.shape)
        check_input_grad(self, conv, x, up, atol=1e-4)
        check_param_grads(self, conv, x, up, atol=1e-4)
        for cls, ndim in ((nn.ConvTranspose1D, 1), (nn.ConvTranspose2D, 2),
                          (nn.ConvTranspose4D, 4), (nn.ConvTranspose5D, 5),
                          (nn.ConvTranspose6D, 6)):
            c = cls(1, 2, kernel_size=2, rng=self.rng)
            self.assertEqual(c.ndim, ndim)
            self.assertEqual(c.forward(self.rng.normal(size=(1, *([2] * ndim), 1))).shape,
                             (1, *([3] * ndim), 2))

    def test_convtransposend_validation(self):
        with self.assertRaises(ValueError):
            nn.ConvTransposeND(1, 1, kernel_size=2, ndim=7)
        with self.assertRaises(ValueError):
            nn.ConvTranspose2D(1, 1, kernel_size=2, stride=2, output_padding=2)
        conv = nn.ConvTranspose2D(2, 1, kernel_size=2, rng=self.rng)
        with self.assertRaises(ValueError):
            conv.forward(self.rng.normal(size=(1, 2, 2, 3)))


class UpsampleNDTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(109)

    def test_upsamplend_1_to_6_dims_grad(self):
        for ndim in range(1, 7):
            up = nn.UpsampleND(scale=2, ndim=ndim)
            x = self.rng.normal(size=(1, *([2] * ndim), 2))
            y = up.forward(x)
            self.assertEqual(y.shape, (1, *([4] * ndim), 2))
            idx = (0,) * (ndim + 1)
            self.assertTrue(np.allclose(y[idx], x[idx]))
            upstream = self.rng.normal(size=y.shape)
            check_input_grad(self, up, x, upstream, atol=1e-5)

    def test_upsamplend_tuple_scale_and_validation(self):
        up = nn.UpsampleND(scale=(2, 3, 1), ndim=3)
        x = self.rng.normal(size=(1, 2, 2, 2, 1))
        y = up.forward(x)
        self.assertEqual(y.shape, (1, 4, 6, 2, 1))
        self.assertEqual(float(y[0, 1, 2, 1, 0]), float(x[0, 0, 0, 1, 0]))
        with self.assertRaises(ValueError):
            nn.UpsampleND(scale=2, ndim=7)
        with self.assertRaises(ValueError):
            up.forward(self.rng.normal(size=(1, 2, 2, 1)))


class GroupedConvTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(113)

    def test_grouped_convnd_3d_and_4d_grad(self):
        for ndim in (3, 4):
            conv = nn.ConvND(4, 4, kernel_size=2, ndim=ndim, stride=1, padding=0,
                             groups=2, rng=self.rng)
            self.assertEqual(conv.W.data.shape, (2,) * ndim + (2, 4))
            x = self.rng.normal(size=(1, *([2] * ndim), 4))
            y = conv.forward(x)
            self.assertEqual(y.shape, (1, *([1] * ndim), 4))
            up = self.rng.normal(size=y.shape)
            check_input_grad(self, conv, x, up, atol=1e-4)
            check_param_grads(self, conv, x, up, atol=1e-4)

    def test_depthwise_conv3d_grad_and_param_count(self):
        conv = nn.Conv3D(3, 3, kernel_size=2, stride=1, padding=0, groups=3,
                         rng=self.rng)
        self.assertEqual(conv.W.data.shape, (2, 2, 2, 1, 3))
        x = self.rng.normal(size=(1, 2, 2, 2, 3))
        y = conv.forward(x)
        self.assertEqual(y.shape, (1, 1, 1, 1, 3))
        up = self.rng.normal(size=y.shape)
        check_input_grad(self, conv, x, up, atol=1e-4)
        check_param_grads(self, conv, x, up, atol=1e-4)

    def test_grouped_convtransposend_3d_grad(self):
        conv = nn.ConvTranspose3D(4, 4, kernel_size=2, stride=2, padding=1,
                                  output_padding=1, groups=2, rng=self.rng)
        self.assertEqual(conv.W.data.shape, (2, 2, 2, 2, 4))
        x = self.rng.normal(size=(1, 2, 2, 2, 4))
        y = conv.forward(x)
        self.assertEqual(y.shape, (1, 3, 3, 3, 4))
        up = self.rng.normal(size=y.shape)
        check_input_grad(self, conv, x, up, atol=1e-4)
        check_param_grads(self, conv, x, up, atol=1e-4)

    def test_grouped_conv_validation(self):
        with self.assertRaises(ValueError):
            nn.Conv3D(3, 4, kernel_size=2, groups=2)
        with self.assertRaises(ValueError):
            nn.Conv4D(4, 5, kernel_size=2, groups=2)
        with self.assertRaises(ValueError):
            nn.ConvND(4, 4, kernel_size=2, ndim=3, groups=0)
        with self.assertRaises(ValueError):
            nn.ConvTranspose3D(4, 4, kernel_size=2, groups=3)
        c = nn.Conv3D(4, 6, kernel_size=2, groups=2, rng=self.rng)
        self.assertEqual(c.forward(self.rng.normal(size=(1, 2, 2, 2, 4))).shape,
                         (1, 1, 1, 1, 6))


if __name__ == "__main__":
    unittest.main()