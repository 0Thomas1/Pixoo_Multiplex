import sys, os, pytest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient

from src.services.device import PixooDevice
from src.config import settings
from src.main import create_app


def test_unreachable_ip_fails_fast_and_reports_disconnected():
	with patch("src.services.device.probe_pixoo_ip", return_value=False), \
		patch("src.services.device.discover_lan_pixoo_ip", return_value=None):
		device = PixooDevice(
			pixoo_ip="192.0.2.99",
			simulated=False,
			connect_timeout=0.5,
			auto_discover_fallback=True,
		)
		assert device.connected is False
		assert device.pixoo is None
		assert device.ip == "192.0.2.99"


def test_unreachable_ip_falls_back_to_discovered_ip():
	def fake_probe(ip, timeout=3.0):
		return ip == "192.168.0.100"

	mock_pixoo_cls = MagicMock()
	with patch("src.services.device.probe_pixoo_ip", side_effect=fake_probe), \
		patch("src.services.device.discover_lan_pixoo_ip", return_value="192.168.0.100"):
		device = PixooDevice(
			pixoo_ip="192.168.0.103",
			simulated=False,
			connect_timeout=0.5,
			auto_discover_fallback=True,
			pixoo_cls=mock_pixoo_cls,
		)
		assert device.connected is True
		assert device.ip == "192.168.0.100"
		mock_pixoo_cls.assert_called_once_with("192.168.0.100", simulated=False)


def test_status_endpoint_reports_device_connection_fields():
	orig_sim = settings.pixoo_simulated
	try:
		settings.pixoo_simulated = True
		app = create_app()
		with TestClient(app) as client:
			resp = client.get("/api/v1/status")
			assert resp.status_code == 200
			body = resp.json()
			assert body["device_connected"] is True
			assert body["device_ip"] == "127.0.0.1"
	finally:
		settings.pixoo_simulated = orig_sim


def test_immediate_device_control_endpoint_does_not_pollute_carousel():
	orig_sim = settings.pixoo_simulated
	orig_key = settings.api_key
	try:
		settings.pixoo_simulated = True
		settings.api_key = "secret123"
		app = create_app()
		with TestClient(app) as client:
			# Missing key -> 401
			unauth = client.post("/api/v1/device", json={"functions": [{"name": "set_brightness", "args": [70]}]})
			assert unauth.status_code == 401

			# Drawing command rejected on /device -> 400
			bad = client.post(
				"/api/v1/device",
				json={"functions": [{"name": "clear"}]},
				headers={"X-API-Key": "secret123"},
			)
			assert bad.status_code == 400

			# Valid device control executes immediately without registering in carousel
			ok = client.post(
				"/api/v1/device",
				json={"app_id": "admin_cli", "functions": [{"name": "set_brightness", "args": [70]}]},
				headers={"X-API-Key": "secret123"},
			)
			assert ok.status_code == 200
			assert ok.json()["status"] == "executed"

			# Pure device control via /request also executes immediately without carousel pollution
			ok_req = client.post(
				"/api/v1/request",
				json={"app_id": "admin_req", "functions": [{"name": "set_brightness", "args": [80]}]},
				headers={"X-API-Key": "secret123"},
			)
			assert ok_req.status_code == 200
			assert ok_req.json()["status"] == "executed"

			st = client.get("/api/v1/status").json()
			assert st["carousel"] == []
			assert st["apps"] == []
	finally:
		settings.pixoo_simulated = orig_sim
		settings.api_key = orig_key


def test_frame_png_and_preview_reflect_drawn_pixels():
	import io, time
	from PIL import Image

	orig_sim = settings.pixoo_simulated
	try:
		settings.pixoo_simulated = True
		app = create_app()
		with TestClient(app) as client:
			resp = client.post(
				"/api/v1/request",
				json={
					"app_id": "preview_app",
					"duration": 1,
					"functions": [
						{"name": "fill_rgb", "args": [10, 200, 30]},
						{"name": "draw_pixel_at_location_rgb", "args": [5, 7, 255, 0, 128]},
						{"name": "push"},
					],
				},
			)
			assert resp.status_code == 200

			# Wait for worker_loop to render the frame
			pixel_matched = False
			for _ in range(25):
				png_resp = client.get("/api/v1/frame.png?scale=1")
				assert png_resp.status_code == 200
				assert png_resp.headers["content-type"] == "image/png"
				img = Image.open(io.BytesIO(png_resp.content))
				assert img.size == (64, 64)
				if img.getpixel((5, 7)) == (255, 0, 128) and img.getpixel((0, 0)) == (10, 200, 30):
					pixel_matched = True
					break
				time.sleep(0.1)

			assert pixel_matched, f"Expected drawn pixels in frame.png, got (0,0)={img.getpixel((0,0))}, (5,7)={img.getpixel((5,7))}"
			assert client.get("/api/v1/frame.png?scale=0").status_code == 422
			assert client.get("/api/v1/frame.png?scale=17").status_code == 422

			preview = client.get("/preview")
			assert preview.status_code == 200
			assert "/api/v1/frame.png" in preview.text
			assert "/api/v1/status" in preview.text
	finally:
		settings.pixoo_simulated = orig_sim


def test_device_control_returns_503_when_disconnected_and_502_on_error():
	orig_sim = settings.pixoo_simulated
	orig_key = settings.api_key
	try:
		settings.pixoo_simulated = True
		settings.api_key = "secret123"
		app = create_app()
		with TestClient(app) as client:
			# Simulate disconnected device -> 503
			app.state.manager.device.connected = False
			r503 = client.post(
				"/api/v1/device",
				json={"functions": [{"name": "set_brightness", "args": [50]}]},
				headers={"X-API-Key": "secret123"},
			)
			assert r503.status_code == 503

			# Simulate device command failure -> 502
			app.state.manager.device.connected = True
			app.state.manager.device.commands["set_brightness"] = MagicMock(side_effect=RuntimeError("boom"))
			r502 = client.post(
				"/api/v1/device",
				json={"functions": [{"name": "set_brightness", "args": [50]}]},
				headers={"X-API-Key": "secret123"},
			)
			assert r502.status_code == 502
	finally:
		settings.pixoo_simulated = orig_sim
		settings.api_key = orig_key


def test_connect_catches_pixoo_init_exception():
	bad_cls = MagicMock(side_effect=RuntimeError("driver init failed"))
	with patch("src.services.device.probe_pixoo_ip", return_value=True):
		device = PixooDevice(
			pixoo_ip="192.168.0.100",
			simulated=False,
			connect_timeout=0.5,
			auto_discover_fallback=False,
			pixoo_cls=bad_cls,
		)
		assert device.connected is False
		assert device.pixoo is None
