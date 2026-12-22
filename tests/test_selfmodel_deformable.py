import unittest

import amika_ng  # noqa: F401  (确保加载工程私有 NumPy)
import numpy as np

from amika_ng.selfmodel import (DeformableConvND, DeformableConv2D,
                                DeformableConv3D, DeformableConv4D, nn)


def numerical_grad(fn, arr, eps=1e-6):
    grad = np.zeros_like(arr)
    it = np.nditer(arr, flags=["multi_index"])
    while not it.finished:
        idx = it.multi_index
        old = arr[idx]
        arr[idx] = old + eps
        plus = float(fn())
        arr[idx] = old - eps
        minus = float(fn())
        arr[idx] = old
        grad[idx] = (plus - minus) / (2.0 * eps)
        it.iternext()
    return grad


class DeformableConvTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(7)

    def test_zero_offsets_matches_convnd(self):
        conv_d = DeformableConv2D(2, 3, kernel_size=2, stride=1, padding=1,
                                  rng=self.rng)
        conv = nn.ConvND(2, 3, kernel_size=2, ndim=2, stride=1, padding=1,
                         rng=self.rng)
        conv.W.data = conv_d.W.data.copy()
        conv.b.data = conv_d.b.data.copy()
        x = self.rng.normal(size=(1, 4, 4, 2))
        y_d = conv_d.forward(x)
        y = conv.forward(x)
        np.testing.assert_allclose(y_d, y, atol=1e-10)
        up = self.rng.normal(size=y.shape)
        dx_d = conv_d.backward(up)
        conv.zero_grad()
        conv.forward(x)
        dx = conv.backward(up)
        np.testing.assert_allclose(dx_d, dx, atol=1e-10)
        np.testing.assert_allclose(conv_d.W.grad, conv.W.grad, atol=1e-10)
        np.testing.assert_allclose(conv_d.b.grad, conv.b.grad, atol=1e-10)

    def test_numeric_grad_input_offsets_and_params(self):
        conv = DeformableConv2D(2, 2, kernel_size=2, stride=1, padding=0,
                                rng=self.rng)
        x = self.rng.normal(size=(1, 4, 4, 2))
        offsets = self.rng.normal(scale=0.3, size=(1, 3, 3, 8))
        up = self.rng.normal(size=(1, 3, 3, 2))
        y = conv.forward(x, offsets)
        dx, doff = conv.backward_with_offset_grad(up)
        dx_an = dx.copy()
        doff_an = doff.copy()
        dW_an = conv.W.grad.copy()
        db_an = conv.b.grad.copy()

        dx_num = numerical_grad(
            lambda: np.sum(conv.forward(x, offsets) * up), x, eps=1e-6)
        doff_num = numerical_grad(
            lambda: np.sum(conv.forward(x, offsets) * up), offsets, eps=1e-6)
        dW_num = numerical_grad(
            lambda: np.sum(conv.forward(x, offsets) * up), conv.W.data, eps=1e-6)
        db_num = numerical_grad(
            lambda: np.sum(conv.forward(x, offsets) * up), conv.b.data, eps=1e-6)

        np.testing.assert_allclose(dx_an, dx_num, atol=2e-4, rtol=1e-4)
        np.testing.assert_allclose(doff_an, doff_num, atol=2e-4, rtol=1e-4)
        np.testing.assert_allclose(dW_an, dW_num, atol=2e-4, rtol=1e-4)
        np.testing.assert_allclose(db_an, db_num, atol=2e-4, rtol=1e-4)
        self.assertEqual(y.shape, (1, 3, 3, 2))

    def test_offset_changes_output_and_shape_options(self):
        conv = DeformableConv2D(2, 3, kernel_size=(2, 3), stride=(2, 1),
                                padding=(0, 1), dilation=(1, 2), rng=self.rng)
        x = self.rng.normal(size=(2, 6, 6, 2))
        z = conv.forward(x)
        self.assertEqual(z.shape, (2, 3, 4, 3))
        off = self.rng.normal(scale=1.0, size=(2, 3, 4, 12))
        y = conv.forward(x, off)
        self.assertEqual(y.shape, z.shape)
        self.assertFalse(np.allclose(y, z))
        up = self.rng.normal(size=y.shape)
        dx, doff = conv.backward_with_offset_grad(up)
        self.assertEqual(dx.shape, x.shape)
        self.assertEqual(doff.shape, off.shape)
        self.assertTrue(np.any(np.abs(doff) > 0))

    def test_3d_deformable_numeric_grad(self):
        conv = DeformableConv3D(2, 2, kernel_size=2, stride=1, padding=0,
                                rng=self.rng)
        x = self.rng.normal(size=(1, 2, 2, 2, 2))
        offsets = self.rng.normal(scale=0.3, size=(1, 1, 1, 1, 24))
        up = self.rng.normal(size=(1, 1, 1, 1, 2))
        y = conv.forward(x, offsets)
        self.assertEqual(y.shape, (1, 1, 1, 1, 2))
        dx, doff = conv.backward_with_offset_grad(up)
        dx_an, doff_an = dx.copy(), doff.copy()
        dW_an, db_an = conv.W.grad.copy(), conv.b.grad.copy()

        dx_num = numerical_grad(
            lambda: np.sum(conv.forward(x, offsets) * up), x, eps=1e-6)
        doff_num = numerical_grad(
            lambda: np.sum(conv.forward(x, offsets) * up), offsets, eps=1e-6)
        dW_num = numerical_grad(
            lambda: np.sum(conv.forward(x, offsets) * up), conv.W.data, eps=1e-6)
        db_num = numerical_grad(
            lambda: np.sum(conv.forward(x, offsets) * up), conv.b.data, eps=1e-6)
        np.testing.assert_allclose(dx_an, dx_num, atol=2e-4, rtol=1e-4)
        np.testing.assert_allclose(doff_an, doff_num, atol=2e-4, rtol=1e-4)
        np.testing.assert_allclose(dW_an, dW_num, atol=2e-4, rtol=1e-4)
        np.testing.assert_allclose(db_an, db_num, atol=2e-4, rtol=1e-4)

    def test_4d_deformable_numeric_grad(self):
        conv = DeformableConv4D(1, 1, kernel_size=1, rng=self.rng)
        x = self.rng.normal(size=(1, 2, 2, 2, 2, 1))
        offsets = self.rng.normal(scale=0.25, size=(1, 2, 2, 2, 2, 4))
        up = self.rng.normal(size=(1, 2, 2, 2, 2, 1))
        conv.forward(x, offsets)
        dx, doff = conv.backward_with_offset_grad(up)
        dx_an, doff_an = dx.copy(), doff.copy()
        dW_an = conv.W.grad.copy()

        dx_num = numerical_grad(
            lambda: np.sum(conv.forward(x, offsets) * up), x, eps=1e-6)
        doff_num = numerical_grad(
            lambda: np.sum(conv.forward(x, offsets) * up), offsets, eps=1e-6)
        dW_num = numerical_grad(
            lambda: np.sum(conv.forward(x, offsets) * up), conv.W.data, eps=1e-6)
        np.testing.assert_allclose(dx_an, dx_num, atol=2e-4, rtol=1e-4)
        np.testing.assert_allclose(doff_an, doff_num, atol=2e-4, rtol=1e-4)
        np.testing.assert_allclose(dW_an, dW_num, atol=2e-4, rtol=1e-4)

    def test_5d_and_6d_deformable_smoke(self):
        cases = [
            (5, (1, 2, 1, 1, 1, 1, 1)),
            (6, (1, 2, 1, 1, 1, 1, 1, 1)),
        ]
        for ndim, shape in cases:
            conv = DeformableConvND(1, 1, kernel_size=1, ndim=ndim, rng=self.rng)
            x = self.rng.normal(size=shape)
            z = conv.forward(x)
            expected = x @ conv.W.data[(0,) * ndim] + conv.b.data
            np.testing.assert_allclose(z, expected, atol=1e-10)
            off_shape = shape[:-1] + (ndim,)
            offsets = self.rng.normal(scale=0.2, size=off_shape)
            y = conv.forward(x, offsets)
            self.assertEqual(y.shape, shape)
            up = self.rng.normal(size=shape)
            dx, doff = conv.backward_with_offset_grad(up)
            self.assertEqual(dx.shape, shape)
            self.assertEqual(doff.shape, off_shape)
            self.assertTrue(np.all(np.isfinite(doff)))
            self.assertTrue(np.any(np.abs(doff) > 0))

    def test_invalid_inputs_rejected(self):
        conv = DeformableConv2D(2, 2, kernel_size=2, rng=self.rng)
        with self.assertRaises(ValueError):
            DeformableConvND(1, 1, kernel_size=1, ndim=7)
        with self.assertRaises(ValueError):
            DeformableConvND(1, 1, kernel_size=1, ndim=0)
        with self.assertRaises(ValueError):
            conv.forward(self.rng.normal(size=(1, 4, 4, 3)))
        x = self.rng.normal(size=(1, 4, 4, 2))
        with self.assertRaises(ValueError):
            conv.forward(x, np.zeros((1, 3, 3, 7)))
        y = conv.forward(x)
        with self.assertRaises(ValueError):
            conv.backward(np.zeros((1, 3, 3, 3)))
        with self.assertRaises(ValueError):
            DeformableConv2D(2, 2, kernel_size=2, stride=0)


if __name__ == "__main__":
    unittest.main()