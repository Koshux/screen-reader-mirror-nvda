# Screen Reader Mirror for NVDA: the local bridge.
# Copyright (C) 2026 James Lanzon
# This file is covered by the GNU General Public License, version 2 or later.
# See the file COPYING for more details.

"""Serves what NVDA says to the Screen Reader Mirror browser extension on this computer.

This module knows nothing about NVDA, so it can be tested on its own. It imports only modules
that NVDA itself uses (see ALLOWED in the tests): NVDA ships the part of Python's standard
library it needs, not all of it, and which part differs between NVDA versions. NVDA 2026.1 has
no ``secrets``, for one. So the small web server here is written on a plain socket, and nothing
is imported from ``http``, ``secrets``, or ``hmac``.

It speaks the protocol of SPEC-010 in the screen-reader-mirror project:

* it listens on 127.0.0.1 only, on a port the system picks, and makes no outgoing connection;
* it answers one request, ``GET /speech``, and only when the request comes from a browser
  extension (``Origin``), is addressed to 127.0.0.1 (``Host``), and carries the pairing code
  (``Authorization: Bearer <code>``);
* after five wrong codes it refuses every request for a minute;
* the answer is a stream of JSON lines: ``hello``, then ``speech`` for each thing said, and a
  ``ping`` every ten seconds;
* a ``speech`` line may say what the words were about (SPEC-014): ``"about"`` is ``tool``,
  ``web`` or ``other``, and is left out when that could not be told. Nothing else about where
  the words came from is ever sent;
* nothing is written to disk, and nothing said before a client connected is sent to it.
"""

import json
import os
import queue
import re
import socket
import threading
import time

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # 32 characters, none easily confused
CODE_LENGTH = 16  # 80 random bits
MAX_FAILURES = 5
LOCK_SECONDS = 60
PING_SECONDS = 10
#: The most utterances held for one slow client before the oldest are dropped.
MAX_QUEUED = 500
#: Origins of browser extension pages. A web page cannot send one of these.
EXTENSION_ORIGIN = re.compile(r"^chrome-extension://[a-p]{32}$")


#: The longest request head that is read. A real one is a few hundred bytes.
MAX_HEAD = 16384
#: How long a connection may take to send its request.
HEAD_SECONDS = 10
#: The words a ``speech`` message may carry as ``about``. Anything else is left out.
ABOUT = ("tool", "web", "other")
REASONS = {
	200: "OK",
	204: "No Content",
	400: "Bad Request",
	401: "Unauthorized",
	403: "Forbidden",
	404: "Not Found",
	405: "Method Not Allowed",
	429: "Too Many Requests",
}


def newCode():
	"""A pairing code: 16 characters from 80 random bits, from the system's random source."""
	# 256 is a multiple of the alphabet's 32, so every character is equally likely.
	return "".join(ALPHABET[byte % len(ALPHABET)] for byte in os.urandom(CODE_LENGTH))


def sameBytes(given, wanted):
	"""Compares in a time that does not depend on where the two differ."""
	difference = len(given) ^ len(wanted)
	for index in range(len(wanted)):
		difference |= wanted[index] ^ (given[index] if index < len(given) else 0)
	return difference == 0


class Bridge:
	"""The loopback server. Create it, call L{start}, pass speech to L{say}, call L{stop}."""

	def __init__(self, version=None, code=None, clock=time.monotonic, pingSeconds=PING_SECONDS, addon=None):
		self.version = version
		#: This add-on's own version, told to the extension so it can say when a newer one exists.
		self.addon = addon
		self.code = code or newCode()
		self.port = None
		self._clock = clock
		self._pingSeconds = pingSeconds
		self._clients = set()
		#: The origin of each connected client, by its queue.
		self._origins = {}
		self._lock = threading.Lock()
		self._failures = 0
		self._lockedUntil = 0.0
		self._listener = None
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

	@property
	def origins(self):
		"""The origins of the extension pages connected now."""
		with self._lock:
			return frozenset(self._origins.values())

	@property
	def address(self):
		"""The address it listens on, or None when stopped."""
		return self._listener.getsockname()[0] if self._listener is not None else None

	def start(self):
		listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
		# 127.0.0.1 only: not reachable from another machine.
		listener.bind(("127.0.0.1", 0))
		listener.listen(8)
		# So the loop below notices a stop without a connection arriving.
		listener.settimeout(0.5)
		self._listener = listener
		self.port = listener.getsockname()[1]
		self._thread = threading.Thread(target=self._accept, args=(listener,), name="screenReaderMirrorBridge", daemon=True)
		self._thread.start()

	def stop(self):
		self._stopped.set()
		with self._lock:
			clients = list(self._clients)
			self._clients.clear()
			self._origins.clear()
		for client in clients:
			client.put(None)
		listener, self._listener = self._listener, None
		if listener is not None:
			try:
				listener.close()
			except OSError:
				pass
		if self._thread is not None and self._thread is not threading.current_thread():
			self._thread.join(2)
		self._thread = None

	def _accept(self, listener):
		while not self._stopped.is_set():
			try:
				connection, _address = listener.accept()
			except socket.timeout:
				continue
			except OSError:
				return  # closed by stop
			threading.Thread(target=self._serve, args=(connection,), name="screenReaderMirrorClient", daemon=True).start()

	def _serve(self, connection):
		try:
			connection.settimeout(HEAD_SECONDS)
			request = _readRequest(connection)
			if request is not None:
				connection.settimeout(None)
				_Handler(self, connection, *request).handle()
		except (ConnectionError, OSError):
			pass  # the panel went away
		finally:
			try:
				connection.close()
			except OSError:
				pass

	def say(self, parts, about=None):
		"""Send one thing the screen reader said to every connected client.

		@param parts: the spoken strings, in order.
		@param about: what the words were about, one of L{ABOUT}, or None when not known.
		Safe to call from any thread; it never blocks.
		"""
		# NVDA drops empty strings from a sequence before it speaks (they are in the sequence an
		# add-on is handed, and not in what is spoken or logged). A string of one space is kept:
		# it is what NVDA says for an empty control.
		parts = [part for part in parts if isinstance(part, str) and part != ""]
		if not parts:
			return
		message = {"type": "speech", "parts": parts}
		if about in ABOUT:
			message["about"] = about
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
			if sameBytes(given, wanted):
				self._failures = 0
				return 200
			self._failures += 1
			if self._failures >= MAX_FAILURES:
				self._failures = 0
				self._lockedUntil = self._clock() + LOCK_SECONDS
			return 401

	def _addClient(self, origin=None):
		client = queue.Queue()
		with self._lock:
			self._clients.add(client)
			if origin:
				self._origins[client] = origin
		return client

	def _removeClient(self, client):
		with self._lock:
			self._clients.discard(client)
			self._origins.pop(client, None)

	def _hello(self):
		"""The first line a client is sent."""
		return {"type": "hello", "nvda": self.version, "addon": self.addon, "about": True}


def _readRequest(connection):
	"""Reads a request's first line and headers. @return: (method, path, headers), or None."""
	data = b""
	while b"\r\n\r\n" not in data:
		if len(data) > MAX_HEAD:
			return None
		chunk = connection.recv(4096)
		if not chunk:
			return None
		data += chunk
	lines = data.split(b"\r\n\r\n", 1)[0].decode("latin-1").split("\r\n")
	first = lines[0].split(" ")
	if len(first) != 3 or not first[2].startswith("HTTP/"):
		return None
	headers = {}
	for line in lines[1:]:
		name, separator, value = line.partition(":")
		if separator:
			headers[name.strip().lower()] = value.strip()
	return first[0].upper(), first[1], headers


class _Handler:
	"""Answers one request. Header names are in lower case."""

	def __init__(self, owner, connection, method, path, headers):
		self.owner = owner
		self.connection = connection
		self.method = method
		self.path = path
		self.headers = headers

	def handle(self):
		if self.method == "OPTIONS":
			self._options()
		elif self.method == "GET":
			self._get()
		else:
			origin = self._gate()
			if origin is not None:
				self._deny(405, "method", origin)

	def _head(self, status, headers):
		lines = ["HTTP/1.1 %d %s" % (status, REASONS.get(status, ""))]
		lines += ["%s: %s" % header for header in headers]
		lines.append("Connection: close")
		self.connection.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))

	def _deny(self, status, reason, origin=None):
		body = json.dumps({"error": reason}).encode("utf-8")
		headers = [("Content-Type", "application/json"), ("Cache-Control", "no-store"), ("Content-Length", str(len(body)))]
		if origin:
			headers.append(("Access-Control-Allow-Origin", origin))
		self._head(status, headers)
		self.connection.sendall(body)

	def _gate(self):
		"""Checks every request must pass. @return: the extension's origin, or None when refused."""
		bridge = self.owner
		origin = self.headers.get("origin") or ""
		fromExtension = bool(EXTENSION_ORIGIN.match(origin))
		# A page whose name was pointed at this machine sends its own name here.
		if self.headers.get("host") != "127.0.0.1:%d" % bridge.port:
			self._deny(403, "host", origin if fromExtension else None)
			return None
		if not fromExtension:
			self._deny(403, "origin")
			return None
		if self.path.split("?", 1)[0] != "/speech":
			self._deny(404, "path", origin)
			return None
		return origin

	def _options(self):
		origin = self._gate()
		if origin is None:
			return
		self._head(
			204,
			[
				("Access-Control-Allow-Origin", origin),
				("Access-Control-Allow-Headers", "authorization"),
				("Access-Control-Allow-Methods", "GET"),
				("Access-Control-Max-Age", "600"),
				("Content-Length", "0"),
			],
		)

	def _get(self):
		bridge = self.owner
		origin = self._gate()
		if origin is None:
			return
		status = bridge._check(self.headers.get("authorization"))
		if status != 200:
			self._deny(status, "locked" if status == 429 else "code", origin)
			return
		# No length: the stream ends when the connection closes.
		self._head(
			200,
			[
				("Content-Type", "application/x-ndjson; charset=utf-8"),
				("Cache-Control", "no-store"),
				("X-Content-Type-Options", "nosniff"),
				("Access-Control-Allow-Origin", origin),
			],
		)
		client = bridge._addClient(origin)
		try:
			self._write(bridge._hello())
			while not bridge._stopped.is_set():
				try:
					message = client.get(timeout=bridge._pingSeconds)
				except queue.Empty:
					message = {"type": "ping"}
				if message is None:
					break
				self._write(message)
		finally:
			bridge._removeClient(client)

	def _write(self, message):
		self.connection.sendall((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
