"""The WebRTC receiver of the live camera pop-up (M5.4, PLAN.md 8.4).

    webrtcbin (one per stream) ! rtph264depay ! h264parse ! v4l2h264dec ! glupload ! qml6glsink
                               ! rtpopusdepay ! opusdec ! ... ! alsasink   (only with sound)

`Receiver` owns one pipeline for the life of the process. Only `webrtcbin` is made and removed per
stream; the decoder stays, and no end of stream ever reaches it, because repeated start and stop
of the Pi's decoder is where its known faults are. All methods run on the GUI thread. GStreamer
calls the pad and promise callbacks on its own threads, so `report` must be thread-safe.

A stream started with sound also gets a sound branch, made and removed with its `webrtcbin`. Sound
never costs the picture: a speaker that is missing or busy leaves it out of the offer, and a fault
in the branch later only makes the stream silent. The speaker on the Pi is UNVERIFIED.

Everything is imported in `load`, so a machine without GStreamer or its Python bindings only loses
live video. The decoder and the sink are parameters: the tests use software ones. The hardware
path (`v4l2h264dec`, dmabuf, `qml6glsink`) is UNVERIFIED until M0.5 and M0.8.
"""

import logging
import time
from collections.abc import Callable, Sequence
from typing import Any

from hapanel.engine.live_video import (
    VideoCandidate,
    VideoOffer,
    VideoReport,
    VideoState,
    is_host_candidate,
)

log = logging.getLogger(__name__)

H264_CAPS = "application/x-rtp,media=video,encoding-name=H264,payload=96,clock-rate=90000"
OPUS_CAPS = (
    "application/x-rtp,media=audio,encoding-name=OPUS,payload=97,clock-rate=48000,"
    "encoding-params=(string)2"
)
# The queue drops the oldest sound when the speaker is slower than the sender, so it never lags.
SOUND = (
    "rtpopusdepay ! opusdec ! audioconvert ! audioresample "
    "! queue leaky=downstream max-size-time=200000000 max-size-buffers=0 max-size-bytes=0 "
    "! {} name=speaker sync=false async=false"
)
SPEAKER = "alsasink"
DECODER = "v4l2h264dec"
OUTPUT = ("glupload", "qml6glsink")
STALL_SECONDS = 5.0  # a stream that shows nothing new for this long has failed


class VideoUnavailable(Exception):
    """This machine cannot receive video; the text names what is missing."""


def load() -> Any:
    """The GStreamer bindings, initialised."""
    try:
        import gi

        for name in ("Gst", "GstSdp", "GstWebRTC"):
            gi.require_version(name, "1.0")
        from gi.repository import Gst, GstSdp, GstWebRTC
    except (ImportError, ValueError):
        raise VideoUnavailable("the GStreamer Python bindings") from None
    if not Gst.init_check(None)[0]:
        raise VideoUnavailable("GStreamer")
    return Gst, GstSdp, GstWebRTC


class Receiver:
    def __init__(
        self, report: Callable[[VideoReport], object], *, decoder: str = DECODER,
        output: Sequence[str] = OUTPUT, speaker: str = SPEAKER, device: str = "default",
    ) -> None:
        self._gst, self._sdp, self._rtc = load()
        gst = self._gst
        self._report = report
        self._id = 0  # 0: no stream
        self._webrtc: Any = None
        self._speaker, self._device = speaker, device
        self._sound: Any = None  # the sound branch of this stream
        self._silent = False  # the branch failed: its sound is dropped
        self._shown = False
        self._since = 0  # pictures older than this belong to an earlier stream
        self._last = 0.0
        self.broken = False  # the decoder or the sink failed: no more live video
        self._pipe = gst.Pipeline.new("live")
        chain = [self._make(name) for name in ("rtph264depay", "h264parse", decoder, *output)]
        if decoder == DECODER:
            gst.util_set_object_arg(chain[2], "capture-io-mode", "dmabuf")
        for element in chain:
            self._pipe.add(element)
        for left, right in zip(chain, chain[1:], strict=False):
            if not left.link(right):
                raise VideoUnavailable("a working video chain")
        self._lasting = chain[2:]  # a fault in one of these ends live video, not only the stream
        self._entry = chain[0].get_static_pad("sink")
        self._entry.add_probe(gst.PadProbeType.EVENT_DOWNSTREAM, self._keep_running)
        self.sink = chain[-1]
        # Live pictures are drawn as they come; waiting for a preroll would never end.
        self.sink.set_property("sync", False)
        self.sink.set_property("async", False)
        self.sink.get_static_pad("sink").add_probe(gst.PadProbeType.BUFFER, self._on_picture)

    def _make(self, name: str) -> Any:
        element = self._gst.ElementFactory.make(name)
        if element is None:
            raise VideoUnavailable(name)
        return element

    def _make_sound(self) -> Any:
        """The sound branch with its speaker open, or None."""
        from gi.repository import GLib

        try:
            sound = self._gst.parse_bin_from_description(SOUND.format(self._speaker), True)
        except GLib.Error as error:
            log.warning("live video: no sound: %s", error.message)
            return None
        speaker = sound.get_by_name("speaker")
        if self._speaker == SPEAKER:
            speaker.set_property("device", self._device)
            speaker.set_property("provide-clock", False)  # the pictures keep the pipeline's clock
        if speaker.set_state(self._gst.State.READY) == self._gst.StateChangeReturn.FAILURE:
            speaker.set_state(self._gst.State.NULL)
            log.warning("live video: no sound: the speaker did not open")
            return None
        return sound

    def start(self, stream: int, sound: bool = False) -> None:
        self.stop()
        if self.broken:
            self._report(VideoState(stream, False))
            return
        gst = self._gst
        self._since = self._now()
        self._id, self._shown = stream, False
        self._webrtc = webrtc = self._make("webrtcbin")
        webrtc.set_property("bundle-policy", self._rtc.WebRTCBundlePolicy.MAX_BUNDLE)
        self._pipe.add(webrtc)
        webrtc.emit(
            "add-transceiver", self._rtc.WebRTCRTPTransceiverDirection.RECVONLY,
            gst.Caps.from_string(H264_CAPS),
        )
        self._silent = False
        self._sound = self._make_sound() if sound else None
        if self._sound is not None:
            webrtc.emit(
                "add-transceiver", self._rtc.WebRTCRTPTransceiverDirection.RECVONLY,
                gst.Caps.from_string(OPUS_CAPS),
            )
        webrtc.connect("on-negotiation-needed", self._on_negotiation, stream)
        webrtc.connect("on-ice-candidate", self._on_candidate, stream)
        webrtc.connect("pad-added", self._on_pad)
        webrtc.connect("notify::connection-state", self._on_connection, stream)
        if self._pipe.set_state(gst.State.PLAYING) == gst.StateChangeReturn.FAILURE:
            self._fail("the video pipeline did not start")
            return
        if self._sound is not None:  # only now, so that it cannot keep the pipeline from starting
            self._pipe.add(self._sound)
            self._sound.sync_state_with_parent()
        webrtc.sync_state_with_parent()

    def answer(self, stream: int, sdp: str) -> None:
        if stream != self._id:
            return
        result, message = self._sdp.SDPMessage.new_from_text(sdp)
        if result != self._sdp.SDPResult.OK:
            self._report(VideoState(stream, False))
            return
        self._webrtc.emit(
            "set-remote-description",
            self._rtc.WebRTCSessionDescription.new(self._rtc.WebRTCSDPType.ANSWER, message),
            self._gst.Promise.new(),
        )

    def candidate(self, message: VideoCandidate) -> None:
        if message.id == self._id:
            self._webrtc.emit("add-ice-candidate", message.line, message.candidate)

    def stop(self) -> None:
        self._id = 0
        webrtc, self._webrtc = self._webrtc, None
        if webrtc is None:
            return
        webrtc.set_state(self._gst.State.NULL)  # first: unlinking a running one posts an error
        peer = self._entry.get_peer()
        if peer is not None:
            peer.unlink(self._entry)
        self._pipe.remove(webrtc)
        sound, self._sound = self._sound, None
        if sound is not None:
            sound.set_state(self._gst.State.NULL)
            self._pipe.remove(sound)
        self.poll()  # what this stream still had to say must not count against the next one

    def _now(self) -> int:
        """The pipeline's running time, which its pictures are stamped with."""
        clock = self._pipe.get_clock()
        return 0 if clock is None else int(clock.get_time() - self._pipe.get_base_time())

    def close(self) -> None:
        self.stop()
        self._pipe.set_state(self._gst.State.NULL)

    def poll(self) -> None:
        """Read the bus. An error of the stream ends it, one of its sound only silences it, and one
        of the decoder ends live video."""
        bus = self._pipe.get_bus()
        while (message := bus.pop_filtered(self._gst.MessageType.ERROR)) is not None:
            error, _debug = message.parse_error()
            source = message.src
            sound = self._sound
            if sound is not None and (source == sound or source.has_as_ancestor(sound)):
                if not self._silent:
                    log.warning("live video: the sound failed: %s", error.domain)
                self._silent = True
                sound.set_locked_state(True)  # it stays off while the pipeline runs
                sound.set_state(self._gst.State.NULL)
                continue
            if any(source == part or source.has_as_ancestor(part) for part in self._lasting):
                self._fail(f"{source.get_name()} failed: {error.domain}")
                return
            if self._id:
                log.warning("live video: the stream failed: %s", error.domain)
                self._report(VideoState(self._id, False))
        if self._id and self._shown and time.monotonic() - self._last > STALL_SECONDS:
            log.warning("live video: the stream stalled")
            self._report(VideoState(self._id, False))

    def _fail(self, reason: str) -> None:
        log.error("live video: %s; it stays off until the next start", reason)
        self.broken = True
        stream = self._id
        self.close()
        if stream:
            self._report(VideoState(stream, False))

    # -- on GStreamer's threads --------------------------------------------------------------

    def _keep_running(self, _pad: Any, info: Any) -> Any:
        ends = info.get_event().type == self._gst.EventType.EOS
        return self._gst.PadProbeReturn.DROP if ends else self._gst.PadProbeReturn.OK

    def _on_picture(self, _pad: Any, info: Any) -> Any:
        stamp = info.get_buffer().pts
        if not self._id or stamp == self._gst.CLOCK_TIME_NONE or stamp < self._since:
            return self._gst.PadProbeReturn.DROP  # left in the decoder by an earlier stream
        self._last = time.monotonic()
        if not self._shown:
            self._shown = True
            self._report(VideoState(self._id, True))
        return self._gst.PadProbeReturn.OK

    def _on_negotiation(self, webrtc: Any, stream: int) -> None:
        promise = self._gst.Promise.new_with_change_func(self._on_offer, webrtc, stream)
        webrtc.emit("create-offer", None, promise)

    def _on_offer(self, promise: Any, webrtc: Any, stream: int) -> None:
        reply = promise.get_reply()  # held: the offer lives only as long as this wrapper
        offer = None if reply is None else reply.get_value("offer")
        if offer is None:
            self._report(VideoState(stream, False))
            return
        webrtc.emit("set-local-description", offer, self._gst.Promise.new())
        self._report(VideoOffer(stream, offer.sdp.as_text()))

    def _on_candidate(self, _webrtc: Any, line: int, candidate: str, stream: int) -> None:
        if is_host_candidate(candidate):
            self._report(VideoCandidate(stream, line, candidate))

    def _on_pad(self, webrtc: Any, pad: Any) -> None:
        if webrtc is not self._webrtc or pad.direction != self._gst.PadDirection.SRC:
            return
        kind = pad.get_property("transceiver").get_property("kind")
        if kind == self._rtc.WebRTCKind.AUDIO:
            sound = self._sound
            if sound is not None and not sound.sinkpads[0].is_linked():
                pad.add_probe(self._gst.PadProbeType.BUFFER, self._on_sound)
                pad.link(sound.sinkpads[0])
                log.info("live video: with sound")
        elif not self._entry.is_linked():
            pad.link(self._entry)

    def _on_sound(self, _pad: Any, _info: Any) -> Any:
        return self._gst.PadProbeReturn.DROP if self._silent else self._gst.PadProbeReturn.OK

    def _on_connection(self, webrtc: Any, _spec: Any, stream: int) -> None:
        state = webrtc.get_property("connection-state")
        if state == self._rtc.WebRTCPeerConnectionState.CONNECTED:
            log.info("live video: connected")
        elif stream == self._id and state in (
            self._rtc.WebRTCPeerConnectionState.FAILED,
            self._rtc.WebRTCPeerConnectionState.CLOSED,
        ):
            self._report(VideoState(stream, False))
