# Screen Reader Mirror for NVDA
# Copyright (C) 2026 James Lanzon
# This file is covered by the GNU General Public License, version 2 or later.
# See the file COPYING for more details.

"""Lets the Screen Reader Mirror browser extension show what NVDA says, as it says it.

Nothing happens until the user chooses "Screen Reader Mirror: show speech in the browser" in
NVDA's Tools menu. Then a local bridge starts (see L{bridge}), a pairing code is shown and
copied to the clipboard, and each thing NVDA says is passed to the extension on this computer.
Choosing the item again stops it. The bridge also stops when NVDA exits.
"""

import addonHandler
import api
import buildVersion
import controlTypes
import globalPluginHandler
import globalVars
import gui
import ui
import wx
from logHandler import log
from scriptHandler import script
from speech import extensions as speechExtensions

from .about import Tracker
from .bridge import Bridge

addonHandler.initTranslation()


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
	# Translators: the name of this add-on's category in NVDA's Input Gestures dialog.
	scriptCategory = _("Screen Reader Mirror")

	def __init__(self):
		super().__init__()
		self._bridge = None
		self._menuItem = None
		#: The object under the mouse, only while NVDA is handling a mouse move.
		self._mouseObject = None
		self._tracker = Tracker(
			isDocument=lambda obj: obj.role == controlTypes.Role.DOCUMENT,
			valueOf=lambda obj: obj.value,
		)
		# On secure screens (sign-in, UAC) the add-on does nothing at all.
		if globalVars.appArgs.secure:
			return
		toolsMenu = gui.mainFrame.sysTrayIcon.toolsMenu
		self._menuItem = toolsMenu.Append(
			wx.ID_ANY,
			# Translators: an item in NVDA's Tools menu. It starts or stops passing speech to the browser extension.
			_("Screen Reader &Mirror: show speech in the browser..."),
		)
		gui.mainFrame.sysTrayIcon.Bind(wx.EVT_MENU, self._onMenu, self._menuItem)

	def terminate(self):
		self._stop()
		if self._menuItem is not None:
			try:
				gui.mainFrame.sysTrayIcon.toolsMenu.Remove(self._menuItem)
			except Exception:
				log.debugWarning("Could not remove the Screen Reader Mirror menu item", exc_info=True)
			self._menuItem = None
		super().terminate()

	def event_mouseMove(self, obj, nextHandler, x, y):
		"""NVDA offers a mouse move to add-ons first, and speaks about it inside nextHandler.

		So what is said during that call is about the object under the mouse, and everything
		else is about the object with the focus.
		"""
		self._mouseObject = obj
		try:
			nextHandler()
		finally:
			self._mouseObject = None

	def _onMenu(self, event):
		wx.CallAfter(self._toggle, True)

	@script(
		# Translators: describes a command in NVDA's Input Gestures dialog.
		description=_("Starts or stops showing what NVDA says in the Screen Reader Mirror browser extension"),
	)
	def script_toggle(self, gesture):
		self._toggle(False)

	def _toggle(self, withDialog):
		if globalVars.appArgs.secure:
			return
		if self._bridge is not None:
			self._stop()
			# Translators: said when speech is no longer passed to the browser extension.
			ui.message(_("Screen Reader Mirror stopped"))
			return
		try:
			self._start()
		except Exception:
			log.error("Screen Reader Mirror could not start its local bridge", exc_info=True)
			# Translators: said when the local connection for the browser extension could not be started.
			ui.message(_("Screen Reader Mirror could not start"))
			return
		pairing = self._bridge.pairing
		api.copyToClip(pairing)
		if withDialog:
			gui.messageBox(
				# Translators: shown after starting. {code} is the pairing code.
				_(
					"Pairing code: {code}\n\n"
					"The code alone is on the clipboard; there is no need to copy it from this message. "
					"Press OK, then in the browser's Screen Reader Mirror side panel "
					'choose "NVDA, live", paste the code, and press Connect.\n\n'
					"While this is on, everything NVDA says is shown in that panel on this computer, "
					"including characters you type. Nothing is saved or sent anywhere else. "
					"Choose this menu item again to stop.",
				).format(code=pairing),
				# Translators: the title of the dialog that shows the pairing code.
				_("Screen Reader Mirror"),
				wx.OK | wx.ICON_INFORMATION,
			)
			# Ctrl+C in a Windows message box copies its whole text. Whatever happened while the
			# dialog was open, the clipboard holds the code alone once it closes.
			api.copyToClip(pairing)
		else:
			# Translators: said after starting with the keyboard command.
			ui.message(_("Screen Reader Mirror started. The pairing code is on the clipboard."))

	def _start(self):
		self._bridge = Bridge(version=buildVersion.version, addon=_ownVersion())
		self._bridge.start()
		speechExtensions.pre_speech.register(self._onSpeech)

	def _stop(self):
		if self._bridge is None:
			return
		speechExtensions.pre_speech.unregister(self._onSpeech)
		bridge, self._bridge = self._bridge, None
		self._tracker.forget()
		try:
			bridge.stop()
		except Exception:
			log.debugWarning("Error stopping the Screen Reader Mirror bridge", exc_info=True)

	def _onSpeech(self, speechSequence=None, **kwargs):
		"""Called by NVDA each time it is about to speak. Strings are speech; the rest are commands."""
		bridge = self._bridge
		if bridge is None or not speechSequence:
			return
		try:
			bridge.say([item for item in speechSequence if isinstance(item, str)], self._about(bridge))
		except Exception:
			log.debugWarning("Screen Reader Mirror could not pass on speech", exc_info=True)

	def _about(self, bridge):
		"""One word for what NVDA is reading now, or None. Never raises, and logs nothing about it."""
		try:
			origins = bridge.origins
			if not origins:
				return None  # nobody is listening: no work is done
			obj = self._mouseObject
			if obj is None:
				obj = api.getFocusObject()
			return self._tracker.about(obj, origins)
		except Exception:
			return None


def _ownVersion():
	"""This add-on's version from its manifest, or None."""
	try:
		return str(addonHandler.getCodeAddon().manifest["version"])
	except Exception:
		return None
