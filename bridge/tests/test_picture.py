"""Comparing two pictures: which share of one changed against the other, at 640x360."""

import re
import unittest
from pathlib import Path

from PIL import Image

from runpilot import picture

VIEW = (90, 110, 130)


def view(spot=None, size=(1280, 720)):
    """A flat picture, with spot (left, top, width, height in pixels) in another colour."""
    image = Image.new("RGB", size, VIEW)
    if spot:
        left, top, width, height = spot
        image.paste((200, 110, 130), (left, top, left + width, top + height))
    return image


class ChangedTests(unittest.TestCase):
    def test_it_is_the_share_of_the_pixels_that_changed(self):
        spot = view((320, 180, 320, 180))
        self.assertEqual(picture.changed(view(), view()), 0)
        self.assertEqual(picture.changed(view(), spot), 1 / 16)
        self.assertEqual(picture.changed(spot, view()), 1 / 16)

    def test_a_pixel_changed_when_one_channel_differs_by_more_than_24(self):
        for channel in range(3):
            for step, share in ((24, 0), (25, 1), (-24, 0), (-25, 1)):
                colour = list(VIEW)
                colour[channel] += step
                other = Image.new("RGB", (1280, 720), tuple(colour))
                self.assertEqual(picture.changed(view(), other), share, (channel, step))
        dimmer = Image.new("RGB", (1280, 720), tuple(c - 24 for c in VIEW))
        self.assertEqual(picture.changed(view(), dimmer), 0, "small steps in three channels don't add up")

    def test_a_region_counts_only_its_own_pixels(self):
        spot = view((640, 360, 128, 72))                    # from the middle, a tenth of the width and height
        for region, share in (([0.5, 0.5, 0.1, 0.1], 1), ([0.5, 0.5, 0.2, 0.1], 0.5), ([0, 0, 0.5, 1], 0),
                              ([0, 0, 1, 1], 0.01), (None, 0.01)):
            self.assertEqual(picture.changed(view(), spot, region), share, region)

    def test_the_smallest_region_still_holds_a_pixel(self):
        corner = view((1278, 718, 2, 2))
        self.assertEqual(picture.changed(view(), corner, [0.9999, 0.9999, 0.0001, 0.0001]), 1)

    def test_captures_of_different_sizes_compare(self):
        large, small = view((480, 270, 480, 270), (1920, 1080)), view((240, 135, 240, 135), (960, 540))
        self.assertEqual(picture.changed(large, small), 0)


class FadeTests(unittest.TestCase):
    def test_a_clear_picture_is_the_one_capture_save_waits_for(self):
        source = Path(__file__).resolve().parents[2] / "plugin" / "RunPilot.Core" / "CaptureArgs.cs"
        waits_for = re.search(r"double Clear = ([0-9.]+);", source.read_text(encoding="utf-8"))
        self.assertIsNotNone(waits_for, "CaptureArgs.cs names no Clear")
        self.assertEqual(float(waits_for.group(1)), picture.CLEAR)


if __name__ == "__main__":
    unittest.main()
