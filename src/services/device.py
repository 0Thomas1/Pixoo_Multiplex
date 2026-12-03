import asyncio
import io
import logging
import requests
from PIL import Image
from pixoo import Pixoo

from ..commands import DRAWING_COMMANDS, DEVICE_CONTROL_COMMANDS
from ..models import Function

logger = logging.getLogger(__name__)

FRAME_WIDTH = 64
FRAME_HEIGHT = 64
FRAME_BYTES = FRAME_WIDTH * FRAME_HEIGHT * 3


class HeadlessSimulator:
	"""Headless replacement for Pixoo's GUI Simulator that captures the latest RGB buffer."""

	def __init__(self, pixoo=None, config=None):
		self.last_buffer: bytes | None = None

	def display(self, buffer, counter):
		if buffer is not None and len(buffer) == FRAME_BYTES:
			self.last_buffer = bytes(buffer)


def probe_pixoo_ip(ip: str, timeout: float = 3.0) -> bool:
	"""Check whether a Pixoo64 responds to Device/GetDeviceTime within timeout."""
	try:
		resp = requests.post(
			f"http://{ip}/post",
			json={"Command": "Device/GetDeviceTime"},
			timeout=timeout,
		)
		return resp.ok and resp.json().get("error_code") == 0
	except Exception:
		return False


def discover_lan_pixoo_ip(timeout: float = 3.0) -> str | None:
	"""Query Divoom's LAN discovery service with a bounded timeout."""
	try:
		resp = requests.post(
			"https://app.divoom-gz.com/Device/ReturnSameLANDevice",
			timeout=timeout,
		)
		if not resp.ok:
			return None
		data = resp.json()
		if data.get("ReturnCode") == 0 and data.get("DeviceList"):
			return data["DeviceList"][0].get("DevicePrivateIP")
	except Exception as e:
		logger.warning(f"LAN Pixoo discovery failed: {e}")
	return None


class PixooDevice:
	"""Owns hardware connection state, serialized command dispatch, and latest RGB framebuffer."""

	def __init__(
		self,
		pixoo_ip: str | None = None,
		simulated: bool = False,
		connect_timeout: float = 3.0,
		auto_discover_fallback: bool = True,
		pixoo_cls=Pixoo,
	):
		self.simulated = simulated
		self.connect_timeout = connect_timeout
		self.auto_discover_fallback = auto_discover_fallback
		self._pixoo_cls = pixoo_cls
		self.ip: str | None = pixoo_ip if pixoo_ip else None
		self.connected: bool = False
		self.pixoo = None
		self.commands: dict = {}
		self.admin_commands = set(DEVICE_CONTROL_COMMANDS)
		self.last_frame_rgb: bytes = bytes(FRAME_BYTES)
		self._exec_lock = asyncio.Lock()
		self.connect()

	def _bind_commands(self):
		all_commands = DRAWING_COMMANDS + DEVICE_CONTROL_COMMANDS
		self.commands = {name: getattr(self.pixoo, name) for name in all_commands}

	def _capture_framebuffer(self):
		if self.pixoo is None:
			return
		sim = getattr(self.pixoo, "_Pixoo__simulator", None)
		if sim is not None and getattr(sim, "last_buffer", None):
			self.last_frame_rgb = sim.last_buffer
			return
		buf = getattr(self.pixoo, "_Pixoo__buffer", None)
		if buf is not None and len(buf) == FRAME_BYTES:
			self.last_frame_rgb = bytes(buf)

	def connect(self) -> bool:
		"""Connect to simulated or physical Pixoo64 without hanging startup on dead IPs."""
		if self.simulated:
			import pixoo.objects.pixoo
			pixoo.objects.pixoo.Simulator = HeadlessSimulator
			self.ip = "127.0.0.1"
			self.pixoo = self._pixoo_cls(self.ip, simulated=True)
			self._bind_commands()
			self.connected = True
			return True

		target_ip = self.ip
		reachable = bool(target_ip and probe_pixoo_ip(target_ip, timeout=self.connect_timeout))

		if not reachable and (self.auto_discover_fallback or not target_ip):
			if target_ip:
				logger.warning(f"Configured PIXOO_IP={target_ip} unreachable within {self.connect_timeout}s; trying LAN discovery.")
			discovered = discover_lan_pixoo_ip(timeout=self.connect_timeout)
			if discovered and discovered != target_ip and probe_pixoo_ip(discovered, timeout=self.connect_timeout):
				logger.info(f"Auto-discovered reachable Pixoo64 at {discovered}")
				target_ip = discovered
				reachable = True

		if not reachable or not target_ip:
			logger.warning(f"No reachable Pixoo64 device found (configured IP: {self.ip or 'none'}). Starting disconnected.")
			self.pixoo = None
			self.commands = {}
			self.connected = False
			return False

		self.ip = target_ip
		try:
			self.pixoo = self._pixoo_cls(target_ip, simulated=False)
			self._bind_commands()
		except Exception as e:
			logger.error(f"Failed to initialize Pixoo driver at {target_ip}: {e}")
			self.pixoo = None
			self.commands = {}
			self.connected = False
			return False
		self.connected = True
		return True

	async def execute(self, app_id: str, functions: list[Function], duration: int | None = None, raise_on_error: bool = False):
		"""Execute allowlisted commands serialized under _exec_lock."""
		async with self._exec_lock:
			if not self.connected and not self.commands:
				logger.warning(f"[{app_id}] Skipping {len(functions)} command(s): Pixoo device not connected")
				if raise_on_error:
					raise ConnectionError("Pixoo device is not connected")
				return

			for function in functions:
				if function.name in self.commands:
					print(f"[{app_id}] {function.name}(args={function.args}, kwargs={function.kwargs})")
					try:
						cmd = self.commands[function.name]
						if function.name == "push" or function.name in self.admin_commands:
							await asyncio.to_thread(cmd, *function.args, **function.kwargs)
						else:
							cmd(*function.args, **function.kwargs)
						if function.name == "push":
							self._capture_framebuffer()
					except Exception as e:
						logger.error(f"[{app_id}] Error executing {function.name}: {e}")
						if raise_on_error:
							raise
				else:
					print(f"[{app_id}] Unknown function: {function.name}")

			if self.simulated and duration is not None:
				logger.info(f"[{app_id}] Rendered simulated frame (duration={duration}s, functions={len(functions)})")

	async def reset_channel(self):
		"""Reset physical display to native clock channel (0) when connected."""
		async with self._exec_lock:
			cmd = self.commands.get("set_channel")
			if cmd:
				try:
					await asyncio.to_thread(cmd, 0)
				except Exception as e:
					logger.error(f"Error resetting display channel on disconnect: {e}")

	def render_png(self, scale: int = 8) -> bytes:
		"""Render the latest 64x64 RGB framebuffer as a crisp nearest-neighbor PNG."""
		img = Image.frombytes("RGB", (FRAME_WIDTH, FRAME_HEIGHT), self.last_frame_rgb)
		if scale > 1:
			img = img.resize((FRAME_WIDTH * scale, FRAME_HEIGHT * scale), Image.Resampling.NEAREST)
		out = io.BytesIO()
		img.save(out, format="PNG")
		return out.getvalue()
