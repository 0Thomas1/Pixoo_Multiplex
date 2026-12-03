import logging
import requests
from dataclasses import dataclass
from typing import Any

from .models import PixooRequest, Function

logger = logging.getLogger(__name__)


@dataclass
class ClientResult:
	"""Result of a client operation.

	Args:
		success: True if the HTTP response was 2xx.
		status_code: HTTP status code.
		data: Parsed JSON dict, or raw text if not JSON.
	"""
	success: bool
	status_code: int
	data: Any


class PixooClient:
	"""Client for interacting with the Pixoo server.

	Args:
		appid: Identifier for this client's app.
		host: Server hostname or IP.
		port: Server port.
		api_key: Optional API key sent as X-API-Key header on every request.
	"""

	def __init__(self, appid: str, host: str, port: int, api_key: str | None = None, timeout: float = 5.0):
		self.appid = appid
		self.host = host
		self.port = port
		self.base_url = f"http://{host}:{port}"
		self.api_key = api_key
		self.timeout = timeout
		self._buffer: list[Function] = []

	def _request(self, method: str, path: str, json: dict | None = None, params: dict | None = None) -> ClientResult:
		"""Make an HTTP request to the server.

		Args:
			method: HTTP method (GET, POST, etc.).
			path: URL path (appended to base_url).
			json: Optional JSON body.
			params: Optional query parameters.

		Returns:
			ClientResult with success, status_code, and data.
		"""
		headers = {}
		if self.api_key:
			headers["X-API-Key"] = self.api_key
		response = requests.request(
			method,
			f"{self.base_url}{path}",
			json=json,
			params=params,
			headers=headers,
			timeout=self.timeout,
		)
		try:
			data = response.json()
		except Exception:
			data = response.text
		return ClientResult(success=response.ok, status_code=response.status_code, data=data)

	def send(self, request: PixooRequest) -> ClientResult:
		"""Send a PixooRequest to the server.

		Args:
			request: The PixooRequest to send.

		Returns:
			ClientResult with the server response.
		"""
		return self._request("POST", "/api/v1/request", json=request.model_dump())

	def get_status(self) -> ClientResult:
		"""Get current server status.

		Returns:
			ClientResult with channels, carousel, and urgent queue info.
		"""
		return self._request("GET", "/api/v1/status")

	def switch_channel(self, app_id: str) -> ClientResult:
		"""Switch to a specific app (manual mode). Requires API key.

		Args:
			app_id: The app_id to switch to.

		Returns:
			ClientResult with switch confirmation.
		"""
		return self._request("POST", "/api/v1/channel/switch", params={"app_id": app_id})

	def set_mode(self, mode: str) -> ClientResult:
		"""Set the display mode. Requires API key.

		Args:
			mode: "carousel" or "manual".

		Returns:
			ClientResult with mode confirmation.
		"""
		return self._request("POST", "/api/v1/mode/set", params={"mode": mode})

	def disconnect(self, clear_screen: bool = False) -> ClientResult:
		"""Send disconnect signal to purge pending queue and unregister from carousel.

		Args:
			clear_screen: If True, reset display to native clock channel.

		Returns:
			ClientResult with server disconnect confirmation.
		"""
		try:
			res = self._request(
				"POST",
				"/api/v1/channel/disconnect",
				params={"app_id": self.appid, "clear_screen": clear_screen},
			)
			if not res.success:
				logger.warning(f"[{self.appid}] Disconnect failed with HTTP {res.status_code}: {res.data}")
			return res
		except Exception as e:
			logger.warning(f"[{self.appid}] Disconnect failed: {e}")
			return ClientResult(success=False, status_code=0, data=str(e))

	def __enter__(self) -> "PixooClient":
		return self

	def __exit__(self, exc_type, exc_val, exc_tb):
		self.disconnect()

	def _send_command(self, name: str, *args, **kwargs) -> ClientResult:
		"""Build and send a single-function PixooRequest.

		Args:
			name: Command name from the server's command registry.
			*args: Positional arguments for the command.
			**kwargs: Keyword arguments for the command.

		Returns:
			ClientResult with the server response.
		"""
		request = PixooRequest(
			app_id=self.appid,
			functions=[Function(name=name, args=list(args), kwargs=kwargs)],
		)
		return self.send(request)

	def _buffer_command(self, name: str, *args, **kwargs) -> "PixooClient":
		"""Append a drawing command to the local frame buffer.

		Args:
			name: Command name from the drawing commands registry.
			*args: Positional arguments for the command.
			**kwargs: Keyword arguments for the command.

		Returns:
			self for method chaining.
		"""
		self._buffer.append(Function(name=name, args=list(args), kwargs=kwargs))
		return self

	def clear(self) -> "PixooClient":
		"""Buffer a command to clear the display.

		Returns:
			self for method chaining.
		"""
		return self._buffer_command("clear")

	def clear_rgb(self, r: int, g: int, b: int) -> "PixooClient":
		"""Buffer a command to clear the display with a specific RGB color.

		Returns:
			self for method chaining.
		"""
		return self._buffer_command("clear_rgb", r, g, b)

	def fill_rgb(self, r: int, g: int, b: int) -> "PixooClient":
		"""Buffer a command to fill the entire display with a color.

		Args:
			r: Red component (0-255).
			g: Green component (0-255).
			b: Blue component (0-255).

		Returns:
			self for method chaining.
		"""
		return self._buffer_command("fill_rgb", r, g, b)

	def draw_text(self, text: str, x: int, y: int, r: int, g: int, b: int) -> "PixooClient":
		"""Buffer a command to draw text at a location.

		Args:
			text: Text to draw.
			x: X coordinate.
			y: Y coordinate.
			r: Red component (0-255).
			g: Green component (0-255).
			b: Blue component (0-255).

		Returns:
			self for method chaining.
		"""
		return self._buffer_command("draw_text_at_location_rgb", text, x, y, r, g, b)

	def draw_text_at_location_rgb(self, text: str, x: int, y: int, r: int, g: int, b: int) -> "PixooClient":
		"""Alias for draw_text."""
		return self.draw_text(text, x, y, r, g, b)

	def draw_pixel(self, x: int, y: int, r: int, g: int, b: int) -> "PixooClient":
		"""Buffer a command to draw a single pixel.

		Args:
			x: X coordinate.
			y: Y coordinate.
			r: Red component (0-255).
			g: Green component (0-255).
			b: Blue component (0-255).

		Returns:
			self for method chaining.
		"""
		return self._buffer_command("draw_pixel_at_location_rgb", x, y, r, g, b)

	def draw_pixel_at_location_rgb(self, x: int, y: int, r: int, g: int, b: int) -> "PixooClient":
		"""Alias for draw_pixel."""
		return self.draw_pixel(x, y, r, g, b)

	def draw_line(self, x1: int, y1: int, x2: int, y2: int, r: int, g: int, b: int) -> "PixooClient":
		"""Buffer a command to draw a line between two points.

		Args:
			x1: Start X coordinate.
			y1: Start Y coordinate.
			x2: End X coordinate.
			y2: End Y coordinate.
			r: Red component (0-255).
			g: Green component (0-255).
			b: Blue component (0-255).

		Returns:
			self for method chaining.
		"""
		return self._buffer_command("draw_line_from_start_to_stop_rgb", x1, y1, x2, y2, r, g, b)

	def draw_filled_rectangle(self, x1: int, y1: int, x2: int, y2: int, r: int, g: int, b: int) -> "PixooClient":
		"""Buffer a command to draw a filled rectangle.

		Args:
			x1: Top-left X coordinate.
			y1: Top-left Y coordinate.
			x2: Bottom-right X coordinate.
			y2: Bottom-right Y coordinate.
			r: Red component (0-255).
			g: Green component (0-255).
			b: Blue component (0-255).

		Returns:
			self for method chaining.
		"""
		return self._buffer_command("draw_filled_rectangle_from_top_left_to_bottom_right_rgb", x1, y1, x2, y2, r, g, b)

	def draw_character(self, char: str, x: int, y: int, r: int, g: int, b: int) -> "PixooClient":
		"""Buffer a command to draw a single character at a location.

		Args:
			char: Character to draw.
			x: X coordinate.
			y: Y coordinate.
			r: Red component (0-255).
			g: Green component (0-255).
			b: Blue component (0-255).

		Returns:
			self for method chaining.
		"""
		return self._buffer_command("draw_character_at_location_rgb", char, x, y, r, g, b)

	def draw_image(self, image_data: str, x: int = 0, y: int = 0) -> "PixooClient":
		"""Buffer a command to draw an image at a location.

		Args:
			image_data: Base64-encoded image data.
			x: X coordinate (default 0).
			y: Y coordinate (default 0).

		Returns:
			self for method chaining.
		"""
		return self._buffer_command("draw_image_at_location", image_data, x, y)

	def push(self, duration: int = 5, urgent: bool = False, replace: bool = False) -> ClientResult:
		"""Push all buffered drawing commands as a single atomic frame to the display.

		Args:
			duration: Seconds to display this frame (default 5).
			urgent: Whether this frame should preempt active carousel frames (default False).
			replace: If True, discard any older pending frames for this app before enqueueing (default False).

		Returns:
			ClientResult with the server response.
		"""
		if not any(f.name == "push" for f in self._buffer):
			self._buffer.append(Function(name="push", args=[], kwargs={}))
		functions = list(self._buffer)
		self._buffer.clear()
		request = PixooRequest(
			app_id=self.appid,
			functions=functions,
			duration=duration,
			urgent=urgent,
			replace=replace,
		)
		return self.send(request)

	# --- Device Control Commands (Execute Immediately) ---

	def set_brightness(self, brightness: int) -> ClientResult:
		"""Set screen brightness immediately (requires API key).

		Args:
			brightness: Brightness level (0-100).

		Returns:
			ClientResult with the server response.
		"""
		return self._send_command("set_brightness", brightness)

	def set_screen(self, on: bool) -> ClientResult:
		"""Turn screen on or off immediately (requires API key).

		Args:
			on: True for screen on, False for screen off.

		Returns:
			ClientResult with the server response.
		"""
		return self._send_command("set_screen_on" if on else "set_screen_off")

	def reboot(self) -> ClientResult:
		"""Reboot the display immediately (requires API key).

		Returns:
			ClientResult with the server response.
		"""
		return self._send_command("reboot")

	def set_channel(self, channel: int) -> ClientResult:
		"""Set hardware channel immediately (requires API key).

		Args:
			channel: Hardware channel index.

		Returns:
			ClientResult with the server response.
		"""
		return self._send_command("set_channel", channel)
