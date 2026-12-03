# Screen Reader Mirror for NVDA

An NVDA add-on. It lets the [Screen Reader Mirror](https://github.com/Koshux/screen-reader-mirror)
browser extension show what NVDA says, as it says it, so a sighted developer can read NVDA's
real words with its speech muted.

It replaces the terminal helper (`pnpm nvda:listen`) of the main project. With the add-on there
is no terminal to keep open and no NVDA logging level to change, so NVDA does not write your
key presses to its log.

**Status: first version, not yet tried inside NVDA.** The part that serves speech to the
browser is tested on its own and against the extension. The part that plugs into NVDA (the
Tools menu item, the speech hook) was written from NVDA 2026.3's public source and has not been
run in NVDA yet.

## Install

```sh
python build.py
```

This writes `dist/screenReaderMirror-0.2.0.nvda-addon`. Open that file (or use NVDA menu, Tools,
Add-on Store, Install from external source) and restart NVDA when asked. Needs NVDA 2026.1 or
later.

## Use

1. NVDA menu, Tools, **Screen Reader Mirror: show speech in the browser...** A dialog shows a
   pairing code, which is also copied to the clipboard.
2. In the browser's Screen Reader Mirror side panel, choose **NVDA, live (its real words)**,
   paste the code, press **Connect**.
3. Use NVDA. Each thing it says appears as a line in the panel.
4. Choose the Tools menu item again to stop. It also stops when NVDA exits.

A keyboard command can be assigned in NVDA's Input Gestures dialog, under Screen Reader Mirror.

## What it does, stated in full

- It is off until you choose the menu item. Nothing runs before that.
- While on, it listens on `127.0.0.1` only, on a port the system picks. It is not reachable
  from another machine and makes no outgoing connection.
- It answers one request, `GET /speech`, and only when the request comes from a browser
  extension, is addressed to `127.0.0.1`, and carries the pairing code. A web page cannot meet
  the first condition. After five wrong codes it refuses everything for a minute. The code is
  new each time it is started.
- It passes on what NVDA is about to speak: the text only. That is everything NVDA says, in
  any program, including characters as you type them.
- With each thing said it passes on one word for what NVDA was reading: `tool` (a page of the
  connected extension itself), `web` (some other document that has an address), or `other`.
  To choose the word it reads the address of the document NVDA is in, compares it with the
  connected extension's own, and drops it. The address, the window's title, and the program's
  name are never passed on, logged, or kept. When it cannot tell, it passes on no word.
- It saves nothing and logs no speech. Nothing said before the panel connected is sent.
- On secure screens (sign-in, UAC prompts) it does nothing.

## Develop

```sh
python -m unittest discover -s tests
```

`addon/globalPlugins/screenReaderMirror/bridge.py` is tested without NVDA. It imports only
modules that NVDA's own code uses, and a test holds it to that list: NVDA ships part of Python's
standard library, not all of it, and the part differs between versions (NVDA 2026.1 has no
`secrets`, which stopped 0.1.2 from loading there). `__init__.py` is the NVDA side. The protocol is SPEC-010 of the main
project; the extension does not know whether the helper or this add-on is on the other end.

## Licence

GNU General Public License, version 2 or later (see `COPYING`), as NVDA add-ons are. The main
Screen Reader Mirror project is MIT and shares no code with this one; the two talk only over
the local connection described above.
