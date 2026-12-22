import unittest

import amika_ng  # noqa: F401
import numpy as np

from amika_ng.selfmodel import (RoIAlignND, DeformableRoIAlignND,
                                RoIAlign4D, RoIAlign5D, RoIAlign6D,
                                DeformableRoIAlign4D, DeformableRoIAlign5D,
                                DeformableRoIAlign6D)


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


class RoIAlignNDTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(41)

    def test_4d_roi_align_numeric_grads(self):
        roi = RoIAlign4D(output_size=(1, 1, 1, 1), sampling_ratio=2)
        x = self.rng.normal(size=(1, 2, 2, 2, 2, 1))
        boxes = np.array([[0.2, 0.1, 0.3, 0.0, 1.6, 1.7, 1.5, 1.8]])
        up = self.rng.normal(size=(1, 1, 1, 1, 1, 1))
        y = roi.forward(x, boxes)
        self.assertEqual(y.shape, (1, 1, 1, 1, 1, 1))
        dx, dboxes = roi.backward_with_box_grad(up)
        dx_an, db_an = dx.copy(), dboxes.copy()
        loss = lambda: np.sum(roi.forward(x, boxes) * up)
        dx_num = numerical_grad(loss, x)
        db_num = numerical_grad(loss, boxes)
        np.testing.assert_allclose(dx_an, dx_num, atol=2e-4, rtol=1e-4)
        np.testing.assert_allclose(db_an, db_num, atol=2e-4, rtol=1e-4)

    def test_4d_deformable_offsets_numeric_grads(self):
        roi = DeformableRoIAlign4D(output_size=(1, 1, 1, 1), sampling_ratio=2)
        x = self.rng.normal(size=(1, 2, 2, 2, 2, 1))
        boxes = np.array([[0.2, 0.1, 0.3, 0.0, 1.6, 1.7, 1.5, 1.8]])
        offsets = self.rng.normal(scale=0.15,
                                  size=(1, 1, 1, 1, 1, 2, 2, 2, 2, 4))
        up = self.rng.normal(size=(1, 1, 1, 1, 1, 1))
        roi.forward(x, boxes, offsets=offsets)
        dx, dboxes = roi.backward_with_box_grad(up)
        doff = roi.offset_grad.copy()
        dx_an, doff_an = dx.copy(), doff.copy()
        loss = lambda: np.sum(roi.forward(x, boxes, offsets=offsets) * up)
        dx_num = numerical_grad(loss, x)
        doff_num = numerical_grad(loss, offsets)
        np.testing.assert_allclose(dx_an, dx_num, atol=2e-4, rtol=1e-4)
        np.testing.assert_allclose(doff_an, doff_num, atol=2e-4, rtol=1e-4)
        with self.assertRaises(ValueError):
            DeformableRoIAlignND(4, (1, 1, 1, 1)).forward(x, boxes)

    def test_5d_6d_roi_align_smoke(self):
        cases = [
            (5, RoIAlign5D, DeformableRoIAlign5D),
            (6, RoIAlign6D, DeformableRoIAlign6D),
        ]
        for d, cls, dcls in cases:
            x = self.rng.normal(size=(1, 2) + (1,) * (d - 1) + (2,))
            boxes = np.array([[0.2] * d + [1.5] * d])
            roi = cls(output_size=1, sampling_ratio=1)
            y = roi.forward(x, boxes)
            self.assertEqual(y.shape, (1,) + (1,) * d + (2,))
            dx = roi.backward(np.ones_like(y))
            self.assertEqual(dx.shape, x.shape)
            self.assertEqual(roi.box_grad.shape, (1, 2 * d))
            # 可变形版本：每维采样 s=1，共 d 个偏移分量
            droi = dcls(output_size=1, sampling_ratio=1)
            offsets = self.rng.normal(scale=0.1,
                                      size=(1,) + (1,) * d + (1,) * d + (d,))
            dy = droi.forward(x, boxes, offsets=offsets)
            self.assertEqual(dy.shape, y.shape)
            ddx, dbox = droi.backward_with_box_grad(np.ones_like(dy))
            self.assertEqual(ddx.shape, x.shape)
            self.assertEqual(dbox.shape, (1, 2 * d))
            self.assertEqual(droi.offset_grad.shape, offsets.shape)
            self.assertTrue(np.all(np.isfinite(droi.offset_grad)))
            self.assertTrue(np.all(np.isfinite(dbox)))

    def test_batch_and_axis_order_mapping(self):
        roi = RoIAlignND(4, (1, 1, 1, 1), sampling_ratio=1)
        x = self.rng.normal(size=(2, 2, 2, 2, 2, 1))
        boxes = np.array([[1, 0.3, 0.4, 0.5, 0.6, 1.3, 1.4, 1.5, 1.6]])
        y = roi.forward(x, boxes)
        self.assertEqual(y.shape, (1, 1, 1, 1, 1, 1))
        dx = roi.backward(np.ones_like(y))
        np.testing.assert_allclose(dx[0], 0.0)
        self.assertGreater(abs(dx[1]).sum(), 0.0)

    def test_invalid_inputs_rejected(self):
        with self.assertRaises(ValueError):
            RoIAlignND(7, 1)
        with self.assertRaises(ValueError):
            RoIAlignND(0, 1)
        with self.assertRaises(ValueError):
            RoIAlignND(4, (1, 1, 1))
        with self.assertRaises(ValueError):
            RoIAlignND(4, (1, 1, 1, 0))
        roi = RoIAlignND(4, 1, sampling_ratio=1)
        x = self.rng.normal(size=(1, 2, 2, 2, 2, 1))
        boxes = np.array([[0.2] * 4 + [1.5] * 4])
        with self.assertRaises(ValueError):
            roi.forward(x, np.zeros((1, 7)))
        with self.assertRaises(ValueError):
            roi.forward(x, np.array([[2] + [0.2] * 4 + [1.5] * 4]))
        with self.assertRaises(ValueError):
            roi.forward(x, boxes, offsets=np.zeros((1, 1, 1, 1, 1, 1, 1, 1, 3)))
        with self.assertRaises(ValueError):
            roi.forward(x[0], boxes)
        y = roi.forward(x, boxes)
        with self.assertRaises(ValueError):
            roi.backward(np.zeros((1, 1, 1, 1, 1, 2)))
        with self.assertRaises(ValueError):
            RoIAlign4D(1, sampling_ratio=0)
        with self.assertRaises(ValueError):
            RoIAlign4D(1, spatial_scale=0)
        self.assertEqual(RoIAlign4D.__name__, "RoIAlign4D")
        self.assertEqual(DeformableRoIAlign6D.__name__, "DeformableRoIAlign6D")


if __name__ == "__main__":
    unittest.main()