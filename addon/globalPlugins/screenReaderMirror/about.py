# Screen Reader Mirror for NVDA: what an utterance was about.
# Copyright (C) 2026 James Lanzon
# This file is covered by the GNU General Public License, version 2 or later.
# See the file COPYING for more details.

"""Works out one word for what NVDA was reading when it spoke (SPEC-014 in screen-reader-mirror).

The browser extension shows what NVDA says about a web page. NVDA also speaks about the
extension's own panel when the mouse or the keyboard goes there, and about every other program.
So that the extension can set those words apart, each utterance is sent with one of three words:

* ``tool``: the object is in a page of the connected extension itself;
* ``web``: it is in some other document that has an address;
* ``other``: anything else.

The address of the document is read here, compared, and dropped. It is never sent, logged, or
kept: only the word is. This module imports nothing, knows nothing about NVDA, and is handed the
two things it needs to ask of an object, so it can be tested on its own.
"""

TOOL = "tool"
WEB = "web"
OTHER = "other"
WORDS = (TOOL, WEB, OTHER)

#: How far up from an object its document is looked for. A page nests far less deeply than this
#: between a control and its document; the limit is there so the walk always ends.
MAX_STEPS = 30

_SCHEME_START = "abcdefghijklmnopqrstuvwxyz"
_SCHEME_REST = _SCHEME_START + "0123456789+.-"


def isAddress(value):
	"""True for text that starts as an address does: a scheme and a colon."""
	if not isinstance(value, str):
		return False
	scheme, colon, _rest = value.partition(":")
	if not colon or not scheme or scheme[0].lower() not in _SCHEME_START:
		return False
	return all(character.lower() in _SCHEME_REST for character in scheme)


def classify(address, origins):
	"""The word for a document's address.

	@param address: the address, or None when the object is in no document that has one.
	@param origins: the origins of the extension pages connected now, as
		``chrome-extension://<id>``. Only these count as the tool: another extension's page is
		an ordinary document.
	"""
	if not isAddress(address):
		return OTHER
	for origin in origins:
		# The whole origin, then a slash: an origin that is only the start of another does not match.
		if address == origin or address.startswith(origin + "/"):
			return TOOL
	return WEB


def addressOf(obj, isDocument, valueOf, maxSteps=MAX_STEPS):
	"""The address of the document an object is in, or None.

	NVDA makes a tree interceptor for a document once the focus has been in it, and that knows
	the address. A document that has only been under the mouse has none, so failing that the
	object's ancestors are searched for the document itself, whose value is its address.
	"""
	interceptor = getattr(obj, "treeInterceptor", None)
	if interceptor is not None:
		address = getattr(interceptor, "documentConstantIdentifier", None)
		if isAddress(address):
			return address
	step = obj
	for _ in range(maxSteps):
		if step is None:
			return None
		if isDocument(step):
			value = valueOf(step)
			# A part of a page marked as a document has no address: keep looking upwards.
			if isAddress(value):
				return value
		step = getattr(step, "parent", None)
	return None


class Tracker:
	"""Gives the word for an object, remembering the answer while NVDA stays on that object.

	It is asked before every utterance, on NVDA's own thread, so it must be quick and must never
	raise: any error gives None, which means "could not tell".
	"""

	def __init__(self, isDocument, valueOf, maxSteps=MAX_STEPS):
		self._isDocument = isDocument
		self._valueOf = valueOf
		self._maxSteps = maxSteps
		self.forget()

	def forget(self):
		self._object = None
		self._origins = None
		self._word = None

	def about(self, obj, origins):
		"""@return: ``tool``, ``web``, ``other``, or None when it cannot be told."""
		if obj is None:
			return None
		try:
			origins = frozenset(origins)
			if obj is self._object and origins == self._origins:
				return self._word
			word = classify(addressOf(obj, self._isDocument, self._valueOf, self._maxSteps), origins)
		except Exception:
			# Not remembered: the next utterance tries again.
			self.forget()
			return None
		self._object, self._origins, self._word = obj, origins, word
		return word
