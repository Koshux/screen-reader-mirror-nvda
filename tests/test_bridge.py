# Tests for the local bridge. Run with: python -m unittest discover -s tests
# Copyright (C) 2026 James Lanzon. GNU General Public License, version 2 or later.

import ast
import http.client
import json
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "addon", "globalPlugins", "screenReaderMirror"))
import bridge as bridgeModule  # noqa: E402
from bridge import Bridge, newCode  # noqa: E402

EXTENSION = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"


class BridgeTest(unittest.TestCase):
	def setUp(self):
		self.now = 1000.0
		self.bridge = Bridge(version="2026.3.1", clock=lambda: self.now, pingSeconds=0.2)
		self.bridge.start()
		self.connections = []

	def tearDown(self):
		for connection in self.connections:
			connection.close()
		self.bridge.stop()

	def ask(self, headers=None, method="GET", path="/speech", host=None):
		connection = http.client.HTTPConnection("127.0.0.1", self.bridge.port, timeout=5)
		self.connections.append(connection)
		connection.putrequest(method, path, skip_host=True)
		connection.putheader("Host", host or "127.0.0.1:%d" % self.bridge.port)
		for name, value in (headers or {}).items():
			connection.putheader(name, value)
		connection.endheaders()
		return connection.getresponse()

	def authorised(self):
		return {"Origin": EXTENSION, "Authorization": "Bearer " + self.bridge.code}

	def waitForClients(self, count):
		for _ in range(200):
			if self.bridge.clientCount == count:
				return
			time.sleep(0.01)
		self.fail("expected %d clients, have %d" % (count, self.bridge.clientCount))

	def test_code(self):
		codes = {newCode() for _ in range(50)}
		self.assertEqual(len(codes), 50)
		for code in codes:
			self.assertRegex(code, r"^[A-HJ-NP-Z2-9]{16}$")
		self.assertEqual(self.bridge.pairing, "%d-%s" % (self.bridge.port, self.bridge.code))

	def test_speech_is_sent_once_from_the_moment_of_connecting(self):
		self.bridge.say(["said before anyone connected"])
		response = self.ask(self.authorised())
		self.assertEqual(response.status, 200)
		self.assertEqual(response.getheader("Access-Control-Allow-Origin"), EXTENSION)
		self.assertEqual(response.getheader("Cache-Control"), "no-store")
		self.assertEqual(json.loads(response.readline()), {"type": "hello", "nvda": "2026.3.1"})
		self.waitForClients(1)
		self.bridge.say(["heading", "level 1", "Café ünï"])
		self.bridge.say([])  # nothing spoken: not sent
		self.bridge.say(["", ""])  # empty strings are not spoken by NVDA: not sent
		self.bridge.say(["button", None, "", "Accept"])  # only strings are speech, and not empty ones
		self.assertEqual(json.loads(response.readline()), {"type": "speech", "parts": ["heading", "level 1", "Café ünï"]})
		self.assertEqual(json.loads(response.readline()), {"type": "speech", "parts": ["button", "Accept"]})
		self.assertEqual(json.loads(response.readline()), {"type": "ping"})  # quiet: a ping follows

	def test_refusals(self):
		code = self.bridge.code
		self.assertEqual(self.ask({"Origin": EXTENSION}).status, 401)
		self.assertEqual(self.ask({"Origin": EXTENSION, "Authorization": "Bearer WRONG"}).status, 401)
		self.assertEqual(self.ask({"Authorization": "Bearer " + code}).status, 403)  # no Origin
		web = self.ask({"Origin": "https://example.com", "Authorization": "Bearer " + code})
		self.assertEqual(web.status, 403)
		self.assertIsNone(web.getheader("Access-Control-Allow-Origin"))
		self.assertEqual(self.ask({"Origin": "null", "Authorization": "Bearer " + code}).status, 403)
		self.assertEqual(self.ask(self.authorised(), host="evil.example:%d" % self.bridge.port).status, 403)
		self.assertEqual(self.ask(self.authorised(), path="/other").status, 404)
		self.assertEqual(self.ask(self.authorised(), method="POST").status, 405)

	def test_preflight(self):
		ok = self.ask({"Origin": EXTENSION, "Access-Control-Request-Headers": "authorization"}, method="OPTIONS")
		self.assertEqual(ok.status, 204)
		self.assertEqual(ok.getheader("Access-Control-Allow-Origin"), EXTENSION)
		self.assertEqual(ok.getheader("Access-Control-Allow-Headers"), "authorization")
		self.assertEqual(self.ask({"Origin": "https://example.com"}, method="OPTIONS").status, 403)

	def test_lock_after_five_wrong_codes(self):
		for _ in range(5):
			self.assertEqual(self.ask({"Origin": EXTENSION, "Authorization": "Bearer NOPE"}).status, 401)
		self.assertEqual(self.ask(self.authorised()).status, 429)  # even the right code
		self.now += 61
		self.assertEqual(self.ask(self.authorised()).status, 200)

	def test_stop_ends_the_stream(self):
		response = self.ask(self.authorised())
		response.readline()
		self.waitForClients(1)
		self.bridge.stop()
		self.assertEqual(response.readline(), b"")
		self.bridge = Bridge()  # so tearDown has something to stop
		self.bridge.start()

	def test_a_slow_client_does_not_grow_without_end(self):
		client = self.bridge._addClient()
		for index in range(bridgeModule.MAX_QUEUED + 50):
			self.bridge.say(["line %d" % index])
		self.assertEqual(client.qsize(), bridgeModule.MAX_QUEUED)
		self.assertEqual(client.get()["parts"], ["line 50"])  # the oldest were dropped

	def test_it_only_listens_on_loopback_and_writes_nothing(self):
		self.assertEqual(self.bridge.address, "127.0.0.1")
		with open(bridgeModule.__file__, encoding="utf-8") as source:
			text = source.read()
		code = text.split('"""', 2)[2]  # after the module's description
		# No file is written, no other address is listened on, and no connection is made outward.
		for forbidden in ("open(", "0.0.0.0", "import urllib", "import requests", "create_connection", ".connect(", "connect_ex"):
			self.assertNotIn(forbidden, code, forbidden)

	def test_it_imports_only_what_every_supported_nvda_ships(self):
		# NVDA ships part of the standard library, and which part depends on the version: NVDA
		# 2026.1 has no "secrets", and 0.1.2 failed to load there. These are modules NVDA's own
		# code imports. Add to this list only after checking the oldest supported NVDA.
		allowed = {"json", "os", "queue", "re", "socket", "threading", "time"}
		with open(bridgeModule.__file__, encoding="utf-8") as source:
			tree = ast.parse(source.read())
		imported = set()
		for node in ast.walk(tree):
			if isinstance(node, ast.Import):
				imported.update(alias.name.split(".")[0] for alias in node.names)
			elif isinstance(node, ast.ImportFrom):
				imported.add((node.module or "").split(".")[0])
		self.assertEqual(imported - allowed, set())

	def test_codes_are_compared_whole(self):
		same = bridgeModule.sameBytes
		self.assertTrue(same(b"Bearer ABC", b"Bearer ABC"))
		for other in (b"", b"Bearer AB", b"Bearer ABCD", b"Bearer ABX", b"bearer ABC"):
			self.assertFalse(same(other, b"Bearer ABC"), other)

	def test_a_request_that_is_not_http_or_is_too_long_gets_no_answer(self):
		import socket as sockets

		for payload in (b"hello\r\n\r\n", b"GET /speech HTTP/1.1\r\nX: " + b"a" * (bridgeModule.MAX_HEAD + 10)):
			probe = sockets.create_connection(("127.0.0.1", self.bridge.port), timeout=5)
			try:
				probe.sendall(payload)
				try:
					self.assertEqual(probe.recv(100), b"")
				except ConnectionError:
					pass  # closed on us: also no answer
			finally:
				probe.close()
		self.assertEqual(self.ask(self.authorised()).status, 200)  # and it still serves


if __name__ == "__main__":
	unittest.main()
