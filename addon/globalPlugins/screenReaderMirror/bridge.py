# Screen Reader Mirror for NVDA: the local bridge.
# Copyright (C) 2026 James Lanzon
# This file is covered by the GNU General Public License, version 2 or later.
# See the file COPYING for more details.

"""Serves what NVDA says to the Screen Reader Mirror browser extension on this computer.

This module uses only Python's standard library and knows nothing about NVDA, so it can be
tested on its own. It speaks the protocol of SPEC-010 in the screen-reader-mirror project:

* it listens on 127.0.0.1 only, on a port the system picks, and makes no outgoing connection;
* it answers one request, ``GET /speech``, and only when the request comes from a browser
  extension (``Origin``), is addressed to 127.0.0.1 (``Host``), and carries the pairing code
  (``Authorization: Bearer <code>``);
* after five wrong codes it refuses every request for a minute;
* the answer is a stream of JSON lines: ``hello``, then ``speech`` for each thing said, and a
  ``ping`` every ten seconds;
* nothing is written to disk, and nothing said before a client connected is sent to it.
"""

import hmac
import json
import queue
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # 32 characters, none easily confused
CODE_LENGTH = 16  # 80 random bits
MAX_FAILURES = 5
LOCK_SECONDS = 60
PING_SECONDS = 10
#: The most utterances held for one slow client before the oldest are dropped.
MAX_QUEUED = 500
#: Origins of browser extension pages. A web page cannot send one of these.
EXTENSION_ORIGIN = re.compile(r"^chrome-extension://[a-p]{32}$")


def newCode():
	"""A pairing code: 16 characters from 80 random bits."""
	return "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))


class Bridge:
	"""The loopback server. Create it, call L{start}, pass speech to L{say}, call L{stop}."""

	def __init__(self, version=None, code=None, clock=time.monotonic, pingSeconds=PING_SECONDS):
		self.version = version
		self.code = code or newCode()
		self.port = None
		self._clock = clock
		self._pingSeconds = pingSeconds
		self._clients = set()
		self._lock = threading.Lock()
		self._failures = 0
		self._lockedUntil = 0.0
		self._server = None
		self._thread = None
		self._stopped = threading.Event()

	@property
	def pairing(self):
		"""What the user pastes into the side panel: ``<port>-<code>``."""
		return "%d-%s" % (self.port, self.code)

	@property
	def clientCount(self):
		with self._lock:
			return len(self._clients)

	def start(self):
		bridge = self

		class Handler(_Handler):
			owner = bridge

		# 127.0.0.1 only: not reachable from another machine.
		self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
		self._server.daemon_threads = True
		self.port = self._server.server_address[1]
		self._thread = threading.Thread(target=self._server.serve_forever, name="screenReaderMirrorBridge", daemon=True)
		self._thread.start()

	def stop(self):
		self._stopped.set()
		with self._lock:
			clients = list(self._clients)
			self._clients.clear()
		for client in clients:
			client.put(None)
		if self._server is not None:
			self._server.shutdown()
			self._server.server_close()
			self._server = None

	def say(self, parts):
		"""Send one thing the screen reader said to every connected client.

		@param parts: the spoken strings, in order.
		Safe to call from any thread; it never blocks.
		"""
		# NVDA drops empty strings from a sequence before it speaks (they are in the sequence an
		# add-on is handed, and not in what is spoken or logged). A string of one space is kept:
		# it is what NVDA says for an empty control.
		parts = [part for part in parts if isinstance(part, str) and part != ""]
		if not parts:
			return
		message = {"type": "speech", "parts": parts}
		with self._lock:
			clients = list(self._clients)
		for client in clients:
			if client.qsize() >= MAX_QUEUED:
				try:
					client.get_nowait()
				except queue.Empty:
					pass
			client.put(message)

	# The methods below are called by the request handler.

	def _check(self, authorization):
		"""@return: 200, 401 (wrong code) or 429 (locked)."""
		with self._lock:
			if self._clock() < self._lockedUntil:
				return 429
			given = (authorization or "").encode("utf-8")
			wanted = ("Bearer " + self.code).encode("utf-8")
			if hmac.compare_digest(given, wanted):
				self._failures = 0
				return 200
			self._failures += 1
			if self._failures >= MAX_FAILURES:
				self._failures = 0
				self._lockedUntil = self._clock() + LOCK_SECONDS
			return 401

	def _addClient(self):
		client = queue.Queue()
		with self._lock:
			self._clients.add(client)
		return client

	def _removeClient(self, client):
		with self._lock:
			self._clients.discard(client)


class _Handler(BaseHTTPRequestHandler):
	owner = None  # set by Bridge.start
	protocol_version = "HTTP/1.1"

	def log_message(self, format, *args):  # noqa: A002
		pass  # nothing is logged: requests carry the pairing code

	def _deny(self, status, reason, origin=None):
		body = json.dumps({"error": reason}).encode("utf-8")
		self.send_response(status)
		self.send_header("Content-Type", "application/json")
		self.send_header("Cache-Control", "no-store")
		self.send_header("Content-Length", str(len(body)))
		self.send_header("Connection", "close")
		if origin:
			self.send_header("Access-Control-Allow-Origin", origin)
		self.end_headers()
		self.wfile.write(body)
		self.close_connection = True

	def _gate(self):
		"""Checks every request must pass. @return: the extension's origin, or None when refused."""
		bridge = self.owner
		origin = self.headers.get("Origin") or ""
		fromExtension = bool(EXTENSION_ORIGIN.match(origin))
		# A page whose name was pointed at this machine sends its own name here.
		if self.headers.get("Host") != "127.0.0.1:%d" % bridge.port:
			self._deny(403, "host", origin if fromExtension else None)
			return None
		if not fromExtension:
			self._deny(403, "origin")
			return None
		if self.path.split("?", 1)[0] != "/speech":
			self._deny(404, "path", origin)
			return None
		return origin

	def do_OPTIONS(self):
		origin = self._gate()
		if origin is None:
			return
		self.send_response(204)
		self.send_header("Access-Control-Allow-Origin", origin)
		self.send_header("Access-Control-Allow-Headers", "authorization")
		self.send_header("Access-Control-Allow-Methods", "GET")
		self.send_header("Access-Control-Max-Age", "600")
		self.send_header("Content-Length", "0")
		self.end_headers()

	def do_POST(self):
		origin = self._gate()
		if origin is not None:
			self._deny(405, "method", origin)

	do_PUT = do_DELETE = do_PATCH = do_POST

	def do_GET(self):
		bridge = self.owner
		origin = self._gate()
		if origin is None:
			return
		status = bridge._check(self.headers.get("Authorization"))
		if status != 200:
			self._deny(status, "locked" if status == 429 else "code", origin)
			return
		self.send_response(200)
		self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
		self.send_header("Cache-Control", "no-store")
		self.send_header("X-Content-Type-Options", "nosniff")
		self.send_header("Access-Control-Allow-Origin", origin)
		self.send_header("Connection", "close")
		self.end_headers()
		self.close_connection = True
		client = bridge._addClient()
		try:
			self._write({"type": "hello", "nvda": bridge.version})
			while not bridge._stopped.is_set():
				try:
					message = client.get(timeout=bridge._pingSeconds)
				except queue.Empty:
					message = {"type": "ping"}
				if message is None:
					break
				self._write(message)
		except (ConnectionError, OSError):
			pass  # the panel went away
		finally:
			bridge._removeClient(client)

	def _write(self, message):
		self.wfile.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
		self.wfile.flush()
