"""The WebRTC receiver against a real sender in this process, with software codecs."""

import os
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from hapanel.engine.live_video import (
    VideoAnswer,
    VideoCandidate,
    VideoOffer,
    VideoReport,
    VideoStart,
    VideoState,
    VideoStop,
    is_host_candidate,
    usable_answer,
)
from hapanel.media import receiver as module

SENDER = (
    "videotestsrc is-live=true ! video/x-raw,width=320,height=240,framerate=15/1 "
    "! x264enc tune=zerolatency key-int-max=15 ! h264parse ! rtph264pay config-interval=-1 pt=96 "
    "! application/x-rtp,media=video,encoding-name=H264,payload=96,clock-rate=90000 "
    "! webrtcbin name=send bundle-policy=max-bundle"
)


@pytest.fixture
def gst() -> Any:
    try:
        return module.load()
    except module.VideoUnavailable:
        if os.environ.get("HAPANEL_QT_REQUIRED") == "1":
            raise
        pytest.skip("GStreamer is not installed; this runs in the CI qt job")


def _until(done: Callable[[], bool], what: str, step: Callable[[], object]) -> None:
    end = time.monotonic() + 20
    while not done():
        assert time.monotonic() < end, what
        step()
        time.sleep(0.01)


class Sender:
    """What go2rtc is to the panel: it answers an offer with a live H.264 picture."""

    def __init__(self, gst: Any, offer: str, to_panel: Callable[[str, int, str], None]) -> None:
        self.gst, self.sdp, self.rtc = gst
        self.to_panel = to_panel
        self.pipe = self.gst.parse_launch(SENDER)
        self.webrtc = self.pipe.get_by_name("send")
        self.webrtc.connect("on-ice-candidate", lambda _w, n, c: to_panel("candidate", n, c))
        self.pipe.set_state(self.gst.State.PLAYING)
        # webrtcbin rejects the offered video while its own input has no format yet.
        pad = self.webrtc.sinkpads[0]
        _until(lambda: pad.get_current_caps() is not None, "the sender's format", lambda: None)
        _result, message = self.sdp.SDPMessage.new_from_text(offer)
        kind = self.rtc.WebRTCSDPType.OFFER
        self.webrtc.emit(
            "set-remote-description", self.rtc.WebRTCSessionDescription.new(kind, message),
            self.gst.Promise.new_with_change_func(self._answer),
        )

    def _answer(self, _promise: Any) -> None:
        self.webrtc.emit(
            "create-answer", None, self.gst.Promise.new_with_change_func(self._made)
        )

    def _made(self, promise: Any) -> None:
        reply = promise.get_reply()  # held: the answer lives only as long as this wrapper
        answer = reply.get_value("answer")
        self.webrtc.emit("set-local-description", answer, self.gst.Promise.new())
        self.to_panel("answer", 0, answer.sdp.as_text())

    def close(self) -> None:
        self.pipe.set_state(self.gst.State.NULL)


class Bench:
    def __init__(self, gst: Any) -> None:
        self.gst = gst
        self.reports: list[VideoReport] = []
        self.from_sender: list[tuple[str, int, str]] = []
        self.receiver = module.Receiver(
            self.reports.append, decoder="avdec_h264", output=("fakesink",)
        )
        self.senders: list[Sender] = []

    def play(self, stream: int) -> None:
        self.receiver.start(stream)
        offers = lambda: [r for r in self.reports if isinstance(r, VideoOffer)]  # noqa: E731
        _until(lambda: bool(offers()) and offers()[-1].id == stream, "offer", self.receiver.poll)
        sdp = offers()[-1].sdp
        assert "H264/90000" in sdp and "a=recvonly" in sdp and "m=audio" not in sdp
        self.from_sender.clear()
        sender = Sender(self.gst, sdp, lambda *got: self.from_sender.append(got))
        self.senders.append(sender)
        passed = 0

        def step() -> None:
            nonlocal passed
            self.receiver.poll()
            for kind, line, text in self.from_sender[:]:
                self.from_sender.remove((kind, line, text))
                if kind == "answer":
                    answer = usable_answer(text)
                    assert answer is not None, text
                    self.receiver.answer(stream, answer)
                elif is_host_candidate(text):
                    self.receiver.candidate(VideoCandidate(stream, line, text))
            found = [r for r in self.reports if isinstance(r, VideoCandidate) and r.id == stream]
            for own in found[passed:]:
                sender.webrtc.emit("add-ice-candidate", own.line, own.candidate)
            passed = len(found)

        try:
            _until(lambda: VideoState(stream, True) in self.reports, "picture", step)
        except AssertionError:
            raise AssertionError(self.describe(sender)) from None

    def describe(self, sender: Sender) -> str:
        lines = []
        for name, pipe, webrtc in (
            ("panel", self.receiver._pipe, self.receiver._webrtc),  # noqa: SLF001
            ("sender", sender.pipe, sender.webrtc),
        ):
            for key in ("connection-state", "ice-connection-state", "signaling-state"):
                lines.append(f"{name} {key} {webrtc.get_property(key).value_nick}")
            it = pipe.iterate_elements()
            while (step := it.next())[0] == self.gst[0].IteratorResult.OK:
                element = step[1]
                lines.append(f"{name} {element.get_name()} {element.get_state(0)[1].value_nick}")
                for pad in element.pads:
                    caps = pad.get_current_caps()
                    lines.append(f"  {pad.get_name()} linked={pad.is_linked()} caps="
                                 f"{None if caps is None else caps.to_string()[:160]}")
            bus = pipe.get_bus()
            while (message := bus.pop()) is not None:
                if message.type in (
                    self.gst[0].MessageType.ERROR, self.gst[0].MessageType.WARNING
                ):
                    lines.append(f"{name} {message.get_structure().to_string()[:300]}")
        lines += [repr(r)[:200] for r in self.reports if not isinstance(r, VideoOffer)]
        return "\n".join(lines)

    def close(self) -> None:
        self.receiver.close()
        for sender in self.senders:
            sender.close()


@pytest.fixture
def bench(gst: Any) -> Iterator[Bench]:
    made = Bench(gst)
    yield made
    made.close()


def test_two_streams_play_through_one_decoder(bench: Bench) -> None:
    decoder = bench.receiver.sink.get_static_pad("sink").get_peer().get_parent_element()
    bench.play(1)
    bench.receiver.stop()
    bench.senders[0].close()
    bench.play(2)
    assert not bench.receiver.broken
    assert bench.reports.count(VideoState(2, True)) == 1
    assert VideoState(1, False) not in bench.reports
    assert decoder.get_state(0)[1] == bench.gst[0].State.PLAYING


def test_a_picture_of_an_earlier_stream_is_not_this_streams(bench: Bench) -> None:
    bench.play(1)
    bench.receiver.stop()
    bench.reports.clear()
    # The decoder may still hand one out after the next stream has started.
    bench.receiver._id, bench.receiver._shown = 2, False  # noqa: SLF001
    bench.receiver._since = 1 << 62  # noqa: SLF001
    gst = bench.gst[0]
    info = type("Info", (), {"get_buffer": lambda _self: type("B", (), {"pts": 5})()})()
    assert bench.receiver._on_picture(None, info) == gst.PadProbeReturn.DROP  # noqa: SLF001
    assert bench.reports == []
    bench.receiver._id = 0  # noqa: SLF001


def test_a_stream_that_stops_sending_has_failed(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "STALL_SECONDS", 1.0)
    bench.play(1)
    bench.senders[0].pipe.set_state(bench.gst[0].State.PAUSED)
    _until(lambda: VideoState(1, False) in bench.reports, "stall", bench.receiver.poll)
    assert not bench.receiver.broken


def test_an_end_of_stream_stops_before_the_decoder(bench: Bench) -> None:
    gst = bench.gst[0]
    seen: list[Any] = []

    def watch(_pad: Any, info: Any) -> Any:
        seen.append(info.get_event().type)
        return gst.PadProbeReturn.OK

    bench.receiver.sink.get_static_pad("sink").add_probe(gst.PadProbeType.EVENT_DOWNSTREAM, watch)
    bench.play(1)
    entry = bench.receiver._entry  # noqa: SLF001
    entry.send_event(gst.Event.new_eos())
    assert gst.EventType.EOS not in seen


def test_a_missing_element_is_named(gst: Any) -> None:
    with pytest.raises(module.VideoUnavailable, match="no-such-decoder"):
        module.Receiver(lambda _m: None, decoder="no-such-decoder")


# -- the video item over the card ------------------------------------------------------------


class FakeReceiver:
    def __init__(self) -> None:
        self.calls: list[Any] = []
        self.broken = False

    def start(self, stream: int) -> None:
        self.calls.append(("start", stream))

    def answer(self, stream: int, sdp: str) -> None:
        self.calls.append(("answer", stream, sdp))

    def candidate(self, message: VideoCandidate) -> None:
        self.calls.append(message)

    def stop(self) -> None:
        self.calls.append("stop")

    def poll(self) -> None: ...

    def close(self) -> None: ...


@pytest.fixture
def screen() -> Iterator[Any]:
    from test_popup_panel import PopupScreen

    made = PopupScreen()
    yield made
    made.view_root.clear()
    made.window.close()


def _camera_popup(screen: Any) -> Any:
    """The open pop-up with one picture card; returns its item."""
    from test_main_view import _picture_view
    from test_view_root import _tree_frame

    from hapanel.engine.popup import PopupView

    port = screen.window.context["popupPort"]
    port.on_popup(PopupView(1, "Door"))
    view = _picture_view()
    port.on_frame(_tree_frame(view))
    screen.settle()
    return view.path


def test_the_live_picture_covers_the_still_only_once_it_exists(screen: Any) -> None:
    from PySide6.QtQuick import QQuickItem

    from hapanel.ui.video import VideoPort, find_slot

    path = _camera_popup(screen)
    root = screen.window.root.contentItem()
    popup = screen.window.context["popupPort"]
    port = VideoPort(lambda name: find_slot(root, name), popup.live_failed)
    item, receiver, sent = QQuickItem(root), FakeReceiver(), []
    item.setVisible(False)
    port.set_send(sent.append)
    port.prepare(lambda _report: (receiver, item))
    port.on_order(VideoStart(3, path))
    port.on_order(VideoAnswer(3, "sdp"))
    screen.settle()
    slot = find_slot(root, path)
    assert slot is not None and item.parentItem() is slot and not item.isVisible()
    assert item.width() == slot.width() > 0
    assert receiver.calls == [("start", 3), ("answer", 3, "sdp")]
    port.report(VideoState(2, True))  # of an earlier stream
    screen.settle()
    assert not item.isVisible()
    port.report(VideoState(3, True))
    screen.settle()
    assert item.isVisible() and sent[-1] == VideoState(3, True)
    port.on_order(VideoStop(3, failed=True))
    screen.settle()
    assert item.parentItem() is root and not item.isVisible() and receiver.calls[-1] == "stop"
    assert screen.window.find("liveFailed").property("visible") is True
    port.close()


def test_a_card_that_appears_after_the_first_picture_still_gets_it(screen: Any) -> None:
    from PySide6.QtQuick import QQuickItem

    from hapanel.ui.video import VideoPort

    item = QQuickItem(screen.window.root.contentItem())
    item.setVisible(False)
    slots: list[Any] = []
    port = VideoPort(lambda _name: slots[-1] if slots else None, lambda: None)
    port.set_send(lambda _message: None)
    port.prepare(lambda _report: (FakeReceiver(), item))
    port.on_order(VideoStart(3, "p"))
    port.report(VideoState(3, True))
    screen.settle()
    assert not item.isVisible()
    slot = QQuickItem(screen.window.root.contentItem())
    slots.append(slot)
    port._poll()  # noqa: SLF001
    assert item.isVisible() and item.parentItem() is slot
    port.close()


def test_without_gstreamer_a_start_is_answered_with_a_failure(screen: Any) -> None:
    from hapanel.ui.video import VideoPort

    def missing(_report: Any) -> Any:
        raise module.VideoUnavailable("a part")

    sent: list[Any] = []
    port = VideoPort(lambda _name: None, lambda: None)
    port.set_send(sent.append)
    port.prepare(missing)
    port.on_order(VideoStart(1, "p"))
    screen.settle()
    assert sent == [VideoState(1, False)]


def test_a_fault_while_setting_up_leaves_the_panel_without_video(screen: Any) -> None:
    from hapanel.ui.video import VideoPort

    def broken(_report: Any) -> Any:
        raise TypeError("x")

    sent: list[Any] = []
    port = VideoPort(lambda _name: None, lambda: None)
    port.set_send(sent.append)
    port.prepare(broken)
    port.on_order(VideoStart(1, "p"))
    screen.settle()
    assert sent == [VideoState(1, False)]


def test_the_sink_takes_the_video_item(gst: Any, screen: Any) -> None:
    """The hand-over of the QML item from Python to qml6glsink (K1). Nothing is drawn here."""
    from hapanel.ui.video import make_receiver

    receiver, item = make_receiver(
        lambda _m: None, screen.window.engine, screen.window.root, decoder="avdec_h264"
    )
    assert receiver.sink.get_property("widget") is not None
    assert item.window() is screen.window.root
    receiver.close()
    item.setParentItem(None)
