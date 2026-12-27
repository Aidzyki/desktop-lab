"""No desktop calls. Test AT-SPI selection and OCR against local fixtures."""
from subprocess import TimeoutExpired
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import elements


WIN = {"pid": 33, "at": [-800, 40], "size": [800, 600], "title": "Docs"}
API = NS(Role=NS(PASSWORD_TEXT="password"), CoordType=NS(WINDOW=1),
         StateType=NS(ACTIVE="active", DEFUNCT="defunct", SHOWING="showing",
                      FOCUSABLE="focusable", FOCUSED="focused"))


def node(name="", *children, states=("showing",), rect=(0, 0, 800, 600), pid=33):
    return NS(get_name=lambda: name, get_child_count=lambda: len(children),
              get_child_at_index=children.__getitem__, get_process_id=lambda: pid,
              get_state_set=lambda: NS(contains=states.__contains__),
              get_role=lambda: NS(value_nick="button"),
              get_extents=lambda _: NS(**dict(zip(("x", "y", "width", "height"), rect))))


class TestElements(unittest.TestCase):
    def test_target_and_coordinates(self):
        button = node("Сохранить", states=("showing", "focused"), rect=(15, 30, 100, 20))
        window = node("Docs", button, node("Скрытый", states=()))
        desktop = node("", node("", node("Docs"), pid=17), node("", node("Other"), window))
        self.assertIs(elements._target(desktop, WIN, API), window)
        result = elements._walk(window, WIN, "", 20, API)
        self.assertEqual(result["elements"], [dict(role="button", name="Сохранить", focused=True,
                                                   x=-735, y=80, width=100, height=20)])
        self.assertIsNone(elements._target(node("", node("", window, window)), WIN, API))

    def test_wrong_geometry_omits_coordinates(self):
        root = node("", node("Button"), rect=(0, 0, 820, 600))
        item = elements._walk(root, WIN, "but", 1, API)["elements"][0]
        self.assertNotIn("x", item)

    def test_password_not_read_or_recognized(self):
        hidden = NS(get_role=lambda: "password")
        result = elements._walk(node("", hidden), WIN, "", 10, API)
        self.assertTrue(result["protected"])
        with patch("elements.capabilities", return_value={"atspi": True, "ocr": True}), \
                patch("elements._atspi", return_value=result), patch("elements._ocr") as ocr:
            self.assertEqual(elements.inspect_ui(WIN)["elements"], [])
            ocr.assert_not_called()

    def test_timeout_and_ocr(self):
        data = b"header\n1 1 0 0 0 0 0 0 800 600 -1 .\n5 1 1 1 1 1 10 10 40 20 93 Save\n5 1 1 1 1 2 55 10 25 20 85 as\n"
        with patch("elements.capabilities", return_value={"atspi": True, "ocr": True, "languages": ["eng"]}), \
                patch("elements.subprocess.check_output", side_effect=[
                    TimeoutExpired("atspi", 1), b"PPM", data.replace(b" ", b"\t")]) as run:
            result = elements.inspect_ui(WIN, query="SAVE AS", limit=1)
            self.assertEqual(result["source"], "ocr")
            self.assertEqual(result["elements"][0], dict(role="text", name="Save as",
                                                        x=-755, y=60, width=70, height=20))
            self.assertIn("-800,40 800x600", run.call_args_list[1].args[0])
            self.assertTrue(all(c.kwargs["timeout"] for c in run.call_args_list))
            word = elements._labels(data.decode().replace(" ", "\t"), WIN, "save", 1)[0]
            self.assertEqual((word["x"], word["width"]), (-770, 40))

    def test_mode_and_parameters(self):
        with patch("elements.capabilities", return_value={"atspi": False, "ocr": True}):
            self.assertIn("error", elements.inspect_ui(WIN, mode="atspi"))
            for args in (dict(window={}), dict(window=WIN, mode="bad"), dict(window=WIN, limit=101)):
                with self.assertRaises(ValueError):
                    elements.inspect_ui(**args)


if __name__ == "__main__":
    unittest.main()
