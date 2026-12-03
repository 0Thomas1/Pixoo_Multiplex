import sys, os, pytest, asyncio, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from src.services.channel_manager import ChannelManager
from src.models import PixooRequest, Function


@pytest.mark.anyio
async def test_carousel_skips_empty_queues():
	manager = ChannelManager("127.0.0.1", simulated=True)
	# Register two apps
	req_b = PixooRequest(app_id="app_b", functions=[Function(name="clear", args=[])], duration=1)
	
	# Only enqueue for app_b, leave app_a with empty queue
	manager.carousel_apps = ["app_a", "app_b"]
	manager.app_queues["app_a"] = asyncio.Queue()
	manager.app_queues["app_b"] = asyncio.Queue()
	await manager.app_queues["app_b"].put(req_b)

	processed = []
	async def mock_send(req):
		processed.append(req.app_id)

	manager.send_to_pixoo = mock_send

	# Start worker loop task
	task = asyncio.create_task(manager.worker_loop())
	await asyncio.sleep(0.3)
	task.cancel()
	try:
		await task
	except asyncio.CancelledError:
		pass

	# app_b must have been processed even though app_a is first and empty!
	assert "app_b" in processed


@pytest.mark.anyio
async def test_manual_mode_auto_reverts_on_idle():
	manager = ChannelManager("127.0.0.1", simulated=True)
	manager.mode = "manual"
	manager.manual_app = "app_manual"
	manager.app_queues["app_manual"] = asyncio.Queue()
	# Set last active time to 35 seconds ago
	manager.last_manual_active_time = time.time() - 35

	task = asyncio.create_task(manager.worker_loop())
	await asyncio.sleep(0.2)
	task.cancel()
	try:
		await task
	except asyncio.CancelledError:
		pass

	assert manager.mode == "carousel"
	assert manager.manual_app is None


@pytest.mark.anyio
async def test_manual_mode_timeout_disabled():
	# 0 disables auto-revert
	manager = ChannelManager("127.0.0.1", simulated=True, manual_mode_timeout=0)
	manager.mode = "manual"
	manager.manual_app = "app_manual"
	manager.app_queues["app_manual"] = asyncio.Queue()
	manager.last_manual_active_time = time.time() - 100

	task = asyncio.create_task(manager.worker_loop())
	await asyncio.sleep(0.2)
	task.cancel()
	try:
		await task
	except asyncio.CancelledError:
		pass

	# Mode should still be manual because timeout is 0
	assert manager.mode == "manual"
	assert manager.manual_app == "app_manual"


@pytest.mark.anyio
async def test_carousel_survives_shrink_past_index():
	manager = ChannelManager("127.0.0.1", simulated=True)
	await manager.enqueue_request(PixooRequest(app_id="a", functions=[Function(name="clear")], duration=1))
	await manager.enqueue_request(PixooRequest(app_id="b", functions=[Function(name="clear")], duration=1))

	task = asyncio.create_task(manager.worker_loop())
	await asyncio.sleep(0.1)
	await manager.disconnect_app("b", clear_screen=False)
	await manager.enqueue_request(PixooRequest(app_id="a", functions=[Function(name="clear")], duration=0))
	await asyncio.sleep(1.2)

	assert not task.done(), f"worker_loop crashed: {task.exception()}"
	task.cancel()
	try:
		await task
	except asyncio.CancelledError:
		pass


@pytest.mark.anyio
async def test_urgent_drain_clears_stale_interrupt_event():
	manager = ChannelManager("127.0.0.1", simulated=True)
	await manager.enqueue_urgent_request(
		PixooRequest(app_id="alert", functions=[Function(name="clear")], duration=0, urgent=True, is_admin=True)
	)
	assert manager.interrupt_event.is_set()

	task = asyncio.create_task(manager.worker_loop())
	await asyncio.sleep(0.15)
	assert not manager.interrupt_event.is_set()

	task.cancel()
	try:
		await task
	except asyncio.CancelledError:
		pass


@pytest.mark.anyio
async def test_disconnect_during_urgent_does_not_truncate_next_carousel_frame():
	manager = ChannelManager("127.0.0.1", simulated=True)
	timings = []
	orig_sleep = manager.sleep_interruptible

	async def tracked_sleep(duration, interruptable):
		t0 = time.monotonic()
		interrupted = await orig_sleep(duration, interruptable)
		timings.append((duration, interruptable, interrupted, round(time.monotonic() - t0, 3)))
		return interrupted

	manager.sleep_interruptible = tracked_sleep

	await manager.enqueue_request(PixooRequest(app_id="a", functions=[Function(name="clear")], duration=3))
	await manager.enqueue_request(PixooRequest(app_id="b", functions=[Function(name="clear")], duration=1))
	task = asyncio.create_task(manager.worker_loop())
	await asyncio.sleep(0.1)

	await manager.enqueue_urgent_request(
		PixooRequest(app_id="alert", functions=[Function(name="clear")], duration=1, urgent=True, is_admin=True)
	)
	await asyncio.sleep(0.1)

	await manager.disconnect_app("a", clear_screen=True)
	await asyncio.sleep(2.2)

	task.cancel()
	try:
		await task
	except asyncio.CancelledError:
		pass

	b_entry = timings[-1]
	assert b_entry[0] == 1 and b_entry[2] is False and b_entry[3] >= 0.9, f"Unexpected timing: {timings}"


@pytest.mark.anyio
async def test_replace_mode_keeps_only_latest_frame():
	manager = ChannelManager("127.0.0.1", simulated=True)
	for i in range(5):
		req = PixooRequest(
			app_id="ticker",
			functions=[Function(name="draw_text_at_location_rgb", args=[f"v{i}", 0, 0, 255, 255, 255])],
			duration=1,
			replace=True,
		)
		await manager.enqueue_request(req)

	queue = manager.app_queues["ticker"]
	assert queue.qsize() == 1
	latest = queue.get_nowait()
	assert latest.functions[0].args[0] == "v4"


@pytest.mark.anyio
async def test_default_fifo_keeps_all_frames_when_replace_false():
	manager = ChannelManager("127.0.0.1", simulated=True)
	for i in range(3):
		req = PixooRequest(
			app_id="fifo_app",
			functions=[Function(name="draw_text_at_location_rgb", args=[f"v{i}", 0, 0, 255, 255, 255])],
			duration=1,
		)
		await manager.enqueue_request(req)

	assert manager.app_queues["fifo_app"].qsize() == 3


@pytest.mark.anyio
async def test_urgent_preemption_resumes_at_next_carousel_app():
	manager = ChannelManager("127.0.0.1", simulated=True)
	rendered: list[str] = []

	async def fake_send(request):
		rendered.append(request.app_id)

	manager.send_to_pixoo = fake_send

	for _ in range(2):
		await manager.enqueue_request(PixooRequest(app_id="app_a", functions=[Function(name="clear")], duration=2))
		await manager.enqueue_request(PixooRequest(app_id="app_b", functions=[Function(name="clear")], duration=1))

	task = asyncio.create_task(manager.worker_loop())
	await asyncio.sleep(0.2)
	await manager.enqueue_urgent_request(
		PixooRequest(app_id="doorbell", functions=[Function(name="clear")], duration=0, urgent=True, is_admin=True)
	)
	await asyncio.sleep(0.3)

	task.cancel()
	try:
		await task
	except asyncio.CancelledError:
		pass

	assert rendered[:3] == ["app_a", "doorbell", "app_b"], f"Expected app_b after urgent preemption, got {rendered}"
