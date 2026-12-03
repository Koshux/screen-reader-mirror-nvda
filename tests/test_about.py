# Tests for what an utterance was about. Run with: python -m unittest discover -s tests
# Copyright (C) 2026 James Lanzon. GNU General Public License, version 2 or later.

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "addon", "globalPlugins", "screenReaderMirror"))
import about as aboutModule  # noqa: E402
from about import MAX_STEPS, Tracker, addressOf, classify  # noqa: E402

TOOL = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"
PANEL = TOOL + "/panel.html"
PAGE = "https://example.test/shop?item=1"


class Thing:
	"""A stand-in for an NVDA object."""

	def __init__(self, parent=None, document=False, value=None, interceptor=None):
		self.parent = parent
		self.document = document
		self.value = value
		if interceptor is not None:
			self.treeInterceptor = interceptor


class Interceptor:
	def __init__(self, address):
		self.documentConstantIdentifier = address


def isDocument(obj):
	return obj.document


def valueOf(obj):
	return obj.value


def under(document, depth):
	"""An object `depth` steps below a document."""
	obj = document
	for _ in range(depth):
		obj = Thing(parent=obj)
	return obj


class ClassifyTest(unittest.TestCase):
	def test_the_connected_extension_is_the_tool(self):
		self.assertEqual(classify(PANEL, [TOOL]), "tool")
		self.assertEqual(classify(TOOL + "/panel.html#live", [TOOL]), "tool")
		self.assertEqual(classify(TOOL, [TOOL]), "tool")

	def test_another_extension_is_an_ordinary_document(self):
		self.assertEqual(classify("chrome-extension://ponmlkjihgfedcbaponmlkjihgfedcba/popup.html", [TOOL]), "web")
		# With nobody connected, nothing is the tool.
		self.assertEqual(classify(PANEL, []), "web")

	def test_an_origin_that_is_only_the_start_of_another_does_not_match(self):
		self.assertEqual(classify(TOOL + "x/panel.html", [TOOL]), "web")
		self.assertEqual(classify("https://example.test.evil/", ["https://example.test"]), "web")

	def test_any_other_address_is_web(self):
		for address in (PAGE, "http://127.0.0.1:8080/", "file:///C:/site/index.html", "about:blank"):
			self.assertEqual(classify(address, [TOOL]), "web", address)

	def test_no_address_is_other(self):
		for address in (None, "", "Document1", "C:\\notes.txt"[1:], 12, b"https://x"):
			self.assertEqual(classify(address, [TOOL]), "other", address)


class AddressTest(unittest.TestCase):
	def test_the_tree_interceptor_is_asked_first(self):
		obj = Thing(interceptor=Interceptor(PAGE), parent=Thing(document=True, value="https://other.test/"))
		self.assertEqual(addressOf(obj, isDocument, valueOf), PAGE)

	def test_without_one_the_document_above_gives_it(self):
		# The case this exists for: the mouse over a panel the focus was never in.
		self.assertEqual(addressOf(under(Thing(document=True, value=PANEL), 6), isDocument, valueOf), PANEL)
		# The object may be the document itself.
		self.assertEqual(addressOf(Thing(document=True, value=PAGE), isDocument, valueOf), PAGE)

	def test_an_interceptor_with_no_address_falls_back_to_the_walk(self):
		obj = Thing(interceptor=Interceptor(None), parent=Thing(document=True, value=PAGE))
		self.assertEqual(addressOf(obj, isDocument, valueOf), PAGE)

	def test_a_part_of_a_page_marked_as_a_document_is_passed_over(self):
		page = Thing(document=True, value=PAGE)
		inner = Thing(document=True, value=None, parent=Thing(parent=page))
		self.assertEqual(addressOf(under(inner, 2), isDocument, valueOf), PAGE)

	def test_no_document_gives_none(self):
		self.assertIsNone(addressOf(under(Thing(), 4), isDocument, valueOf))

	def test_the_walk_ends(self):
		document = Thing(document=True, value=PAGE)
		self.assertEqual(addressOf(under(document, MAX_STEPS - 1), isDocument, valueOf), PAGE)
		self.assertIsNone(addressOf(under(document, MAX_STEPS), isDocument, valueOf))
		# An object that is its own parent does not loop for ever.
		loop = Thing()
		loop.parent = loop
		self.assertIsNone(addressOf(loop, isDocument, valueOf))


class TrackerTest(unittest.TestCase):
	def setUp(self):
		self.asked = 0

		def counting(obj):
			self.asked += 1
			return obj.document

		self.tracker = Tracker(counting, valueOf)

	def test_each_kind(self):
		self.assertEqual(self.tracker.about(under(Thing(document=True, value=PANEL), 3), [TOOL]), "tool")
		self.assertEqual(self.tracker.about(under(Thing(document=True, value=PAGE), 3), [TOOL]), "web")
		self.assertEqual(self.tracker.about(under(Thing(), 3), [TOOL]), "other")
		self.assertIsNone(self.tracker.about(None, [TOOL]))

	def test_the_same_object_is_looked_up_once(self):
		obj = under(Thing(document=True, value=PAGE), 5)
		self.assertEqual(self.tracker.about(obj, [TOOL]), "web")
		asked = self.asked
		for _ in range(20):
			self.assertEqual(self.tracker.about(obj, [TOOL]), "web")
		self.assertEqual(self.asked, asked)
		# Another object, or another set of connected pages, is looked up afresh.
		self.tracker.about(under(Thing(document=True, value=PAGE), 1), [TOOL])
		self.assertGreater(self.asked, asked)
		panel = under(Thing(document=True, value=PANEL), 1)
		self.assertEqual(self.tracker.about(panel, []), "web")
		self.assertEqual(self.tracker.about(panel, [TOOL]), "tool")

	def test_an_error_gives_none_and_is_tried_again(self):
		class Broken:
			@property
			def treeInterceptor(self):
				raise RuntimeError("the object has gone")

		broken = Broken()
		self.assertIsNone(self.tracker.about(broken, [TOOL]))
		self.assertIsNone(self.tracker.about(broken, [TOOL]))

		def failing(obj):
			raise OSError("COM error")

		tracker = Tracker(isDocument, failing)
		self.assertIsNone(tracker.about(Thing(document=True, value=PAGE), [TOOL]))

	def test_the_address_is_not_kept(self):
		obj = under(Thing(document=True, value=PAGE), 2)
		self.tracker.about(obj, [TOOL])
		kept = [value for value in vars(self.tracker).values() if isinstance(value, str)]
		self.assertEqual(kept, ["web"])
		self.tracker.forget()
		self.assertEqual([value for value in vars(self.tracker).values() if value is not None and not callable(value) and value != MAX_STEPS], [])

	def test_the_module_imports_nothing_and_writes_nothing(self):
		with open(aboutModule.__file__, encoding="utf-8") as source:
			code = source.read().split('"""', 2)[2]
		for forbidden in ("import ", "open(", "log.", "print("):
			self.assertNotIn(forbidden, code, forbidden)


if __name__ == "__main__":
	unittest.main()
