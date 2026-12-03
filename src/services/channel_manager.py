import asyncio
import logging
import time
from fastapi import HTTPException

from pixoo import Pixoo

from ..commands import DEVICE_CONTROL_COMMANDS
from ..models import PixooRequest
from .device import HeadlessSimulator, PixooDevice

logger = logging.getLogger(__name__)

MAX_QUEUE_SIZE = 100


class ChannelManager:
	"""Owns all scheduling state and delegates hardware execution to PixooDevice.

	Args:
		pixoo_ip: IP address of the Pixoo64 device. If None, auto-discovers.
		simulated: Whether to run in simulated mode without hardware.
	"""

	def __init__(
		self,
		pixoo_ip: str | None = None,
		simulated: bool = False,
		manual_mode_timeout: int = 30,
		app_inactivity_timeout: int = 30,
		device_connect_timeout: float = 3.0,
		device_auto_discover_fallback: bool = True,
		device: PixooDevice | None = None,
	):
		self.simulated = simulated
		self.manual_mode_timeout = manual_mode_timeout
		self.app_inactivity_timeout = app_inactivity_timeout
		self.device = device or PixooDevice(
			pixoo_ip=pixoo_ip,
			simulated=simulated,
			connect_timeout=device_connect_timeout,
			auto_discover_fallback=device_auto_discover_fallback,
			pixoo_cls=Pixoo,
		)
		self.admin_commands = set(DEVICE_CONTROL_COMMANDS)
		self.app_queues = {}     # app_id -> asyncio.Queue[PixooRequest]
		self.carousel_apps = []  # Ordered list of app_ids in carousel rotation
		self.urgent_queue = asyncio.Queue()
		self.interrupt_event = asyncio.Event()
		self.mode = "carousel"   # "carousel" or "manual"
		self.manual_app = None   # selected app in manual mode
		self.last_manual_active_time = time.time()
		self.last_app_activity = {}  # app_id -> timestamp

	@property
	def pixoo(self):
		return self.device.pixoo

	@property
	def commands(self):
		return self.device.commands

	# Backward-compatibility property aliases
	@property
	def channels(self):
		return self.app_queues

	@property
	def channel_0(self):
		return self.carousel_apps

	async def worker_loop(self):
		"""Main loop: drains urgent queue first, then processes channels based on mode.

		In carousel mode, round-robins through all apps, skipping idle queues.
		In manual mode, only processes the selected app, auto-reverting to carousel on idle timeout.

		Returns:
			None. Runs indefinitely until cancelled.
		"""
		carousel_index = 0
		while True:
			# Auto-prune apps that have stopped sending frames (crashed/disconnected)
			if self.app_inactivity_timeout > 0 and self.carousel_apps:
				now = time.time()
				for app in list(self.carousel_apps):
					if now - self.last_app_activity.get(app, now) > self.app_inactivity_timeout:
						logger.info(f"App '{app}' inactive for >{self.app_inactivity_timeout}s. Auto-disconnecting.")
						await self.disconnect_app(app, clear_screen=False)

			# 1. Check for urgent notifications first
			if not self.urgent_queue.empty():
				request = await self.urgent_queue.get()
				self.urgent_queue.task_done()
				if self.urgent_queue.empty():
					self.interrupt_event.clear()
				await self.send_to_pixoo(request)
				await self.sleep_interruptible(request.duration, interruptable=False)
				if self.carousel_apps:
					carousel_index = (carousel_index + 1) % len(self.carousel_apps)
				continue

			# 2. Manual mode: only process the selected app
			if self.mode == "manual" and self.manual_app:
				queue = self.app_queues.get(self.manual_app)
				if queue and not queue.empty():
					request = await queue.get()
					queue.task_done()
					self.last_manual_active_time = time.time()
					await self.send_to_pixoo(request)
					await self.sleep_interruptible(request.duration, interruptable=True)
					continue
				else:
					# Check manual lease timeout (0 disables auto-revert)
					if self.manual_mode_timeout > 0 and time.time() - self.last_manual_active_time > self.manual_mode_timeout:
						logger.info(f"Manual mode lease expired for '{self.manual_app}'. Reverting to carousel.")
						self.mode = "carousel"
						self.manual_app = None
					else:
						await asyncio.sleep(0.2)
						continue

			# 3. Carousel mode: round-robin through all apps, skipping idle apps
			if self.carousel_apps:
				found = False
				for _ in range(len(self.carousel_apps)):
					if not self.carousel_apps:
						break
					carousel_index %= len(self.carousel_apps)
					current_app = self.carousel_apps[carousel_index]
					carousel_index = (carousel_index + 1) % len(self.carousel_apps)
					queue = self.app_queues.get(current_app)
					if queue and not queue.empty():
						request = await queue.get()
						queue.task_done()
						await self.send_to_pixoo(request)
						await self.sleep_interruptible(request.duration, interruptable=True)
						found = True
						break
				if not found:
					await asyncio.sleep(0.5)
			else:
				carousel_index = 0
				await asyncio.sleep(0.5)

	async def sleep_interruptible(self, duration: int, interruptable: bool):
		"""Sleep for a duration, optionally waking early on interrupt.

		Args:
			duration: Seconds to sleep.
			interruptable: If True, wake early when interrupt_event is set.

		Returns:
			True if interrupted, False if the full duration elapsed.
		"""
		if not interruptable:
			await asyncio.sleep(duration)
			return False
		self.interrupt_event.clear()
		if not self.urgent_queue.empty():
			return True
		try:
			await asyncio.wait_for(self.interrupt_event.wait(), timeout=duration)
			self.interrupt_event.clear()
			return True
		except asyncio.TimeoutError:
			return False

	async def send_to_pixoo(self, request: PixooRequest):
		"""Execute all functions in a PixooRequest against the device.

		Args:
			request: The PixooRequest containing functions to execute.

		Returns:
			None.
		"""
		await self.device.execute(request.app_id, request.functions, duration=request.duration)


	async def execute_device_control(self, functions: list, app_id: str = "admin"):
		"""Execute allowlisted device control commands immediately without touching the carousel."""
		invalid = [f.name for f in functions if f.name not in self.admin_commands]
		if invalid:
			raise HTTPException(status_code=400, detail=f"Not device control commands: {', '.join(invalid)}")
		if not self.device.connected:
			raise HTTPException(status_code=503, detail="Pixoo device is not connected")
		try:
			await self.device.execute(app_id, functions, raise_on_error=True)
		except Exception as e:
			raise HTTPException(status_code=502, detail=f"Device command failed: {e}")
		return {
			"status": "executed",
			"app_id": app_id,
			"functions_len": len(functions),
		}

	async def enqueue_request(self, request: PixooRequest):
		"""Add a PixooRequest to the appropriate app channel.

		Args:
			request: The PixooRequest to enqueue.

		Returns:
			Dict with status message and metadata, or error string.
		"""
		has_admin = any(f.name in self.admin_commands for f in request.functions)
		if has_admin and not request.is_admin:
			raise HTTPException(status_code=403, detail="Device control commands require API key")

		if has_admin and all(f.name in self.admin_commands for f in request.functions):
			return await self.execute_device_control(request.functions, app_id=request.app_id)

		self.last_app_activity[request.app_id] = time.time()
		try:
			if request.app_id not in self.carousel_apps:
				self.carousel_apps.append(request.app_id)
				self.app_queues[request.app_id] = asyncio.Queue(maxsize=MAX_QUEUE_SIZE)

			queue = self.app_queues[request.app_id]
			if request.replace:
				while not queue.empty():
					try:
						queue.get_nowait()
						queue.task_done()
					except (asyncio.QueueEmpty, ValueError):
						break

			try:
				queue.put_nowait(request)
			except asyncio.QueueFull:
				queue.get_nowait()
				queue.task_done()
				queue.put_nowait(request)
		except Exception as e:
			return f"Error enqueuing request: {e}"
		return {"status": "request added to queue", "app_id": request.app_id, "functions_len": len(request.functions)}

	async def enqueue_urgent_request(self, request: PixooRequest):
		"""Enqueue an urgent request to preempt active frames.

		Args:
			request: The PixooRequest to enqueue urgently.

		Returns:
			Dict with status confirmation and metadata.
		"""
		self.last_app_activity[request.app_id] = time.time()
		await self.urgent_queue.put(request)
		self.interrupt_event.set()
		return {"status": "urgent request added to queue", "app_id": request.app_id, "functions_len": len(request.functions)}

	async def disconnect_app(self, app_id: str, clear_screen: bool = False):
		"""Disconnect an app, purging its queue and unregistering it from the carousel.

		Args:
			app_id: The application identifier to disconnect.
			clear_screen: If True, reset display to native clock channel.

		Returns:
			Dict with disconnect confirmation and status.
		"""
		purged_count = 0
		queue = self.app_queues.get(app_id)
		if queue:
			while not queue.empty():
				try:
					queue.get_nowait()
					queue.task_done()
					purged_count += 1
				except (asyncio.QueueEmpty, ValueError):
					break

		if app_id in self.carousel_apps:
			self.carousel_apps.remove(app_id)

		self.app_queues.pop(app_id, None)
		self.last_app_activity.pop(app_id, None)

		if self.manual_app == app_id:
			self.manual_app = None
			self.mode = "carousel"

		# If clear_screen requested or all apps have disconnected
		if clear_screen or not self.carousel_apps:
			self.interrupt_event.set()
			await self.device.reset_channel()

		logger.info(f"[{app_id}] Disconnected. Purged {purged_count} pending frames. Remaining apps: {self.carousel_apps}")
		return {
			"status": "disconnected",
			"app_id": app_id,
			"purged_frames": purged_count,
			"remaining_apps": list(self.carousel_apps),
		}

	async def switch_channel(self, app_id: str):
		"""Switch to a specific app (manual mode).

		Args:
			app_id: The app_id to switch to.

		Returns:
			Dict with switch confirmation and current mode.

		Raises:
			ValueError: If the app_id is not in the carousel.
		"""
		if app_id not in self.carousel_apps:
			raise ValueError(f"App '{app_id}' not in carousel")
		self.mode = "manual"
		self.manual_app = app_id
		self.last_manual_active_time = time.time()
		return {"status": "switched", "app_id": app_id, "mode": self.mode}

	async def set_mode(self, mode: str):
		"""Set the display mode.

		Args:
			mode: "carousel" or "manual".

		Returns:
			Dict with mode confirmation.

		Raises:
			ValueError: If mode is not "carousel" or "manual".
		"""
		if mode not in ("carousel", "manual"):
			raise ValueError(f"Invalid mode: {mode}")
		self.mode = mode
		self.manual_app = None if mode == "carousel" else self.manual_app
		return {"status": "mode set", "mode": self.mode}
