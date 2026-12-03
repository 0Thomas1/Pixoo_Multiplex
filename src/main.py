import asyncio
import logging
from contextlib import asynccontextmanager

from dotenv import load_dotenv
load_dotenv()

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse

from .config import settings
from .router import router
from .services.channel_manager import ChannelManager

logging.basicConfig(level=settings.log_level)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
	"""Start the worker loop on startup and cancel on shutdown.

	Args:
		app: The FastAPI application instance.

	Returns:
		Async context manager yielding control to the app.
	"""
	manager = ChannelManager(
		settings.pixoo_ip,
		simulated=settings.pixoo_simulated,
		manual_mode_timeout=settings.manual_mode_timeout,
		app_inactivity_timeout=settings.app_inactivity_timeout,
		device_connect_timeout=settings.device_connect_timeout,
		device_auto_discover_fallback=settings.device_auto_discover_fallback,
	)
	app.state.manager = manager
	task = asyncio.create_task(manager.worker_loop())
	if settings.pixoo_simulated:
		logger.info("Worker loop started in SIMULATED mode (headless mock, no hardware required)")
	elif manager.device.connected:
		logger.info(f"Worker loop started in PHYSICAL mode (device IP: {manager.device.ip})")
	else:
		logger.warning(f"Worker loop started in PHYSICAL mode (device DISCONNECTED, configured IP: {settings.pixoo_ip or 'auto-discovery'})")
	yield
	task.cancel()
	logger.info("Worker loop stopped")


def create_app() -> FastAPI:
	"""Application factory.

	Returns:
		Configured FastAPI application instance.
	"""
	app = FastAPI(lifespan=lifespan)
	app.add_middleware(
		CORSMiddleware,
		allow_origins=settings.cors_origins,
		allow_methods=["*"],
		allow_headers=["*"],
	)
	app.include_router(router, prefix="/api/v1")

	@app.get("/health")
	def health_check():
		"""Liveness healthcheck endpoint for process monitors and orchestrators."""
		return {"status": "ok"}

	@app.get("/preview", response_class=HTMLResponse)
	def preview_page():
		"""Minimal browser preview of the latest 64x64 framebuffer and server status."""
		return """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Pixoo Multiplex Preview</title>
<style>
  body { background: #111; color: #eee; font-family: ui-monospace, monospace; display: flex; flex-direction: column; align-items: center; padding: 24px; gap: 16px; }
  img { width: 512px; height: 512px; image-rendering: pixelated; border: 2px solid #333; background: #000; }
  pre { background: #1c1c1c; padding: 12px 16px; border-radius: 6px; min-width: 512px; box-sizing: border-box; overflow-x: auto; }
</style>
</head>
<body>
  <h3>Pixoo Multiplex 64x64 Live Preview</h3>
  <img id="frame" src="/api/v1/frame.png?scale=8" alt="Pixoo 64x64 preview">
  <pre id="status">Loading status...</pre>
  <script>
    const img = document.getElementById("frame");
    const statusEl = document.getElementById("status");
    async function refresh() {
      img.src = "/api/v1/frame.png?scale=8&t=" + Date.now();
      try {
        const res = await fetch("/api/v1/status", { cache: "no-store" });
        statusEl.textContent = JSON.stringify(await res.json(), null, 2);
      } catch (e) {
        statusEl.textContent = "Status error: " + e;
      }
    }
    refresh();
    setInterval(refresh, 500);
  </script>
</body>
</html>"""

	return app


app = create_app()
