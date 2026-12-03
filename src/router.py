from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

from .dependencies import get_manager, verify_api_key, get_optional_api_key
from .models import DeviceControlRequest, PixooRequest
from .services.channel_manager import ChannelManager

router = APIRouter()


@router.get("/status")
async def get_status(manager: ChannelManager = Depends(get_manager)):
	"""Get current server status.

	Args:
		manager: Injected ChannelManager instance.

	Returns:
		Dict with active channels, carousel order, and urgent queue size.
	"""
	return {
		"status": "running",
		"simulated": manager.simulated,
		"device_connected": manager.device.connected,
		"device_ip": manager.device.ip,
		"mode": manager.mode,
		"manual_app": manager.manual_app,
		"apps": list(manager.app_queues.keys()),
		"channels": list(manager.app_queues.keys()),  # Backward-compatibility alias
		"carousel": manager.carousel_apps,
		"urgent_queue_size": manager.urgent_queue.qsize(),
	}


@router.post("/request")
async def add_request(
	request: PixooRequest,
	manager: ChannelManager = Depends(get_manager),
	api_key: str | None = Depends(get_optional_api_key),
):
	"""Accept a PixooRequest and enqueue it for display.

	Args:
		request: The PixooRequest to enqueue.
		manager: Injected ChannelManager instance.
		api_key: Verified API key from X-API-Key header, if provided.

	Returns:
		Dict with status message and metadata.
	"""
	request.is_admin = bool(api_key)
	if request.is_admin and all(f.name in manager.admin_commands for f in request.functions):
		return await manager.execute_device_control(request.functions, app_id=request.app_id)
	if request.urgent:
		if not request.is_admin:
			raise HTTPException(status_code=403, detail="Urgent requests require API key")
		return await manager.enqueue_urgent_request(request)
	return await manager.enqueue_request(request)


@router.post("/device")
async def device_control(
	request: DeviceControlRequest,
	manager: ChannelManager = Depends(get_manager),
	_api_key: str = Depends(verify_api_key),
):
	"""Execute allowlisted device control commands immediately without registering in the carousel."""
	return await manager.execute_device_control(request.functions, app_id=request.app_id)


@router.post("/channel/switch")
async def switch_channel(
	app_id: str,
	manager: ChannelManager = Depends(get_manager),
	_api_key: str = Depends(verify_api_key),
):
	"""Switch to a specific app (manual mode). Requires authentication.

	Args:
		app_id: The app_id to switch to.
		manager: Injected ChannelManager instance.
		_api_key: Verified API key from X-API-Key header.

	Returns:
		Dict with switch confirmation and current mode.

	Raises:
		HTTPException: 404 if the app_id is not in the carousel.
	"""
	try:
		return await manager.switch_channel(app_id)
	except ValueError as e:
		raise HTTPException(status_code=404, detail=str(e))


@router.post("/mode/set")
async def set_mode(
	mode: str,
	manager: ChannelManager = Depends(get_manager),
	_api_key: str = Depends(verify_api_key),
):
	"""Set the display mode (carousel or manual). Requires authentication.

	Args:
		mode: "carousel" or "manual".
		manager: Injected ChannelManager instance.
		_api_key: Verified API key from X-API-Key header.

	Returns:
		Dict with mode confirmation.

	Raises:
		HTTPException: 400 if mode is invalid.
	"""
	try:
		return await manager.set_mode(mode)
	except ValueError as e:
		raise HTTPException(status_code=400, detail=str(e))


@router.post("/channel/disconnect")
async def disconnect_channel(
	app_id: str,
	clear_screen: bool = False,
	manager: ChannelManager = Depends(get_manager),
):
	"""Disconnect an application, purging pending frames and unregistering from carousel.

	Args:
		app_id: The application identifier to disconnect.
		clear_screen: If True, reset display to native clock channel.
		manager: Injected ChannelManager instance.

	Returns:
		Dict with disconnect confirmation and status.
	"""
	return await manager.disconnect_app(app_id, clear_screen=clear_screen)


@router.get("/frame.png")
async def get_frame_png(
	scale: int = Query(default=8, ge=1, le=16),
	manager: ChannelManager = Depends(get_manager),
):
	"""Return the latest rendered 64x64 RGB framebuffer as a nearest-neighbor scaled PNG."""
	png_bytes = manager.device.render_png(scale=scale)
	return Response(
		content=png_bytes,
		media_type="image/png",
		headers={"Cache-Control": "no-store"},
	)
