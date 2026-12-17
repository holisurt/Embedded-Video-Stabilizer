"""C04 numerical oracles and regressions for the native sampling contract."""

import os
from pathlib import Path
from unittest import TestCase, skipUnless

import cv2
import numpy as np

from embedded_video_stabilizer.gpu import NativeWarp
from embedded_video_stabilizer.stab.warp import WarpRequest, warp_cpu
from scripts.day3c_gpu import Pair, analyze_pair, gpu_warp, pixel_contract


class C04ParityTest(TestCase):
    def test_geometry_oracles_detect_flip_inverse_and_half_pixel_offset(self):
        size = (64, 48)

        def correct(frame, request, _frame_id):
            return warp_cpu(frame, request)

        def flipped(frame, request, _frame_id):
            image, support = warp_cpu(frame, request)
            return image[::-1], support[::-1]

        def inverse(frame, request, _frame_id):
            return warp_cpu(frame, WarpRequest(size, request.output_to_source))

        def half_pixel_bug(frame, request, frame_id):
            if frame_id == 2:
                drift = np.array([[1., 0, .5], [0, 1., .5], [0, 0, 1.]])
                request = WarpRequest(size, drift @ request.source_to_output)
            return warp_cpu(frame, request)

        self.assertTrue(pixel_contract(correct, size)["pass"])
        for fault, gate in ((flipped, "identity_exact"), (inverse, "signed_translation_exact"),
                            (half_pixel_bug, "half_pixel_pass")):
            with self.subTest(fault=fault.__name__):
                observed = pixel_contract(fault, size)
                self.assertFalse(observed[gate])
                self.assertFalse(observed["pass"])

    def test_mask_mismatch_fails_even_if_common_color_is_equal(self):
        image = np.zeros((48, 64, 3), dtype=np.uint8)
        cv2.circle(image, (31, 18), 4, (255, 15, 255), -1)
        expected = np.array([[31., 18.]])
        full = np.ones(image.shape[:2], dtype=bool)
        cut = full.copy()
        cut[0, 1] = False
        geometry, _ = analyze_pair(Pair(image, image, full, full, True, 1), expected)
        final, _ = analyze_pair(Pair(image, image, full, cut, True, 0), expected)
        for result in (geometry, final):
            self.assertEqual(result["maximum"], 0)
            self.assertEqual(result["landmark_max_px"], 0)
            self.assertFalse(result["pass"])

    @skipUnless(os.environ.get("EVS_NATIVE_LIBRARY"), "Set EVS_NATIVE_LIBRARY for the EGL/GLES sampler test")
    def test_native_pixel_contract(self):
        size = (64, 48)
        with NativeWarp(Path(os.environ["EVS_NATIVE_LIBRARY"]), size, require_v3d=False) as backend:
            observed = pixel_contract(lambda image, request, i: gpu_warp(backend, image, request, i), size)
            self.assertTrue(observed["pass"], observed)
