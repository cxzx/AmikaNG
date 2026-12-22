import unittest

import amika_ng  # noqa: F401
import numpy as np

from amika_ng.selfmodel import RoIAlign2D, DeformableRoIAlign2D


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


class RoIAlignTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(23)

    def test_constant_feature_forward(self):
        roi = RoIAlign2D(output_size=(2, 2), sampling_ratio=2)
        x = np.full((1, 4, 4, 3), 2.5)
        boxes = np.array([[0.0, 0.0, 3.0, 3.0]])
        y = roi.forward(x, boxes)
        self.assertEqual(y.shape, (1, 2, 2, 3))
        np.testing.assert_allclose(y, 2.5, atol=1e-12)

    def test_roi_align_numeric_grad_feature_and_boxes(self):
        roi = RoIAlign2D(output_size=(2, 2), spatial_scale=0.5,
                         sampling_ratio=2, aligned=True)
        x = self.rng.normal(size=(1, 5, 5, 2))
        boxes = np.array([[1.2, 0.8, 8.2, 8.6]])
        up = self.rng.normal(size=(1, 2, 2, 2))
        roi.forward(x, boxes)
        dx, dboxes = roi.backward_with_box_grad(up)
        dx_an, db_an = dx.copy(), dboxes.copy()
        loss = lambda: np.sum(roi.forward(x, boxes) * up)
        dx_num = numerical_grad(loss, x)
        db_num = numerical_grad(loss, boxes)
        np.testing.assert_allclose(dx_an, dx_num, atol=2e-4, rtol=1e-4)
        np.testing.assert_allclose(db_an, db_num, atol=2e-4, rtol=1e-4)

    def test_deformable_roi_align_numeric_grads(self):
        roi = DeformableRoIAlign2D(output_size=(2, 2), sampling_ratio=2)
        x = self.rng.normal(size=(1, 4, 4, 2))
        boxes = np.array([[0, 0.3, 0.7, 3.3, 3.6]])  # (K,5) 带 batch 索引
        offsets = self.rng.normal(scale=0.2, size=(1, 2, 2, 2, 2, 2))
        up = self.rng.normal(size=(1, 2, 2, 2))
        roi.forward(x, boxes, offsets=offsets)
        dx, dboxes = roi.backward_with_box_grad(up)
        doff = roi.offset_grad.copy()
        dx_an, db_an, doff_an = dx.copy(), dboxes.copy(), doff.copy()
        loss = lambda: np.sum(roi.forward(x, boxes, offsets=offsets) * up)
        dx_num = numerical_grad(loss, x)
        db_num = numerical_grad(loss, boxes)
        doff_num = numerical_grad(loss, offsets)
        np.testing.assert_allclose(dx_an, dx_num, atol=2e-4, rtol=1e-4)
        np.testing.assert_allclose(doff_an, doff_num, atol=2e-4, rtol=1e-4)
        np.testing.assert_allclose(db_an, db_num[:, 1:], atol=2e-4, rtol=1e-4)
        np.testing.assert_allclose(db_num[:, 0], 0.0, atol=1e-12)

    def test_batch_box_format_and_grad_isolated_to_batch(self):
        roi = RoIAlign2D(output_size=1, sampling_ratio=1)
        x = self.rng.normal(size=(2, 4, 4, 1))
        boxes = np.array([[1, 0.5, 0.5, 3.5, 3.5]])
        up = np.ones((1, 1, 1, 1))
        y = roi.forward(x, boxes)
        self.assertEqual(y.shape, (1, 1, 1, 1))
        dx = roi.backward(up)
        np.testing.assert_allclose(dx[0], 0.0)
        self.assertGreater(abs(dx[1]).sum(), 0.0)
        self.assertEqual(roi.box_grad.shape, (1, 4))

    def test_invalid_inputs_rejected(self):
        roi = RoIAlign2D(output_size=(2, 2), sampling_ratio=2)
        x = self.rng.normal(size=(1, 4, 4, 2))
        boxes = np.array([[0.5, 0.5, 3.5, 3.5]])
        with self.assertRaises(ValueError):
            roi.forward(x, np.array([0.5, 0.5, 3.5, 3.5]))
        with self.assertRaises(ValueError):
            roi.forward(x, np.array([[0, 2, 0.5, 0.5, 3.5, 3.5]]))
        with self.assertRaises(ValueError):
            roi.forward(x, boxes, offsets=np.zeros((1, 2, 2, 2, 2, 1)))
        with self.assertRaises(ValueError):
            roi.forward(x, np.array([[1, 0.5, 0.5, 3.5, 3.5]]))
        y = roi.forward(x, boxes)
        with self.assertRaises(ValueError):
            roi.backward(np.zeros((1, 2, 3, 2)))
        with self.assertRaises(ValueError):
            RoIAlign2D(output_size=(0, 2))
        with self.assertRaises(ValueError):
            RoIAlign2D(output_size=(2, 2), sampling_ratio=0)
        with self.assertRaises(ValueError):
            RoIAlign2D(output_size=(2, 2), spatial_scale=0)


if __name__ == "__main__":
    unittest.main()