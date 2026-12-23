"""The stills decode, worker and image provider (M3.7 stills-ui). CI qt job only."""

from typing import Any

import pytest

from hapanel.engine.layer import Content
from hapanel.engine.present.frame import ConnView, LayerView, StillDelta, UiFrame
from hapanel.engine.present.views import (
    CardTree,
    PictureGlanceView,
    PictureView,
    Rect,
    ViewStyle,
)


@pytest.fixture
def app() -> Any:
    from PySide6.QtGui import QGuiApplication

    return QGuiApplication.instance() or QGuiApplication([])


def _encode(app: Any, fmt: str, width: int = 8, height: int = 6) -> bytes:
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QColor, QImage

    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor("#336699"))
    data = QByteArray()
    buffer = QBuffer(data)
    assert buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buffer, fmt)
    buffer.close()
    return bytes(data.data())


def _png(app: Any) -> bytes:
    return _encode(app, "PNG")


def _jpeg(app: Any) -> bytes:
    return _encode(app, "JPEG")


def test_decode_accepts_a_jpeg_encoded_by_qt(app: Any) -> None:
    from hapanel.ui.stills import decode_jpeg

    image = decode_jpeg(_jpeg(app))
    assert image is not None
    assert (image.width(), image.height()) == (8, 6)


def test_decode_refuses_png_bytes_even_when_the_caller_calls_them_a_jpeg(app: Any) -> None:
    from hapanel.ui.stills import decode_jpeg

    png = _png(app)
    assert decode_jpeg(png) is None
    # PNG bytes behind a JPEG signature: the reader is told jpeg and never sniffs another format.
    assert decode_jpeg(b"\xff\xd8\xff" + png) is None
    assert decode_jpeg(b"\xff\xd8\xff\xe0" + png) is None


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"<svg xmlns='http://www.w3.org/2000/svg' width='4' height='4'></svg>",
        b"GIF89a",
        b"\xff\xd8",
        b"\xff\xd8\xff",
        b"\xff\xd8\xff" + b"\x00" * 64,
        "not bytes",
        None,
    ],
)
def test_decode_refuses_other_bytes(app: Any, data: Any) -> None:
    from hapanel.ui.stills import decode_jpeg

    assert decode_jpeg(data) is None


def test_decode_refuses_an_oversize_jpeg(app: Any) -> None:
    from hapanel.ui.stills import MAX_SIDE, decode_jpeg

    assert decode_jpeg(_encode(app, "JPEG", MAX_SIDE + 1, 1)) is None
    assert decode_jpeg(_encode(app, "JPEG", 1, MAX_SIDE + 1)) is None


def test_the_provider_answers_only_known_ids_of_its_own_form(app: Any) -> None:
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QImage

    from hapanel.ui.stills import StillsProvider, decode_jpeg

    provider = StillsProvider()
    image = decode_jpeg(_jpeg(app))
    assert image is not None
    provider.put(2, 5, image)
    got = provider.requestImage("2/5", QSize(), QSize())
    assert (got.width(), got.height()) == (8, 6)
    for bad in ("2/6", "3/5", "", "2", "2/5/1", "../2/5", "2/5?x", "http://h/2/5", "-2/5", "a/b"):
        empty = provider.requestImage(bad, QSize(), QSize())
        assert isinstance(empty, QImage) and empty.isNull(), bad


def test_the_provider_holds_a_bounded_number_of_images(app: Any) -> None:
    from hapanel.ui.stills import MAX_STORED, StillsProvider, decode_jpeg

    provider = StillsProvider()
    image = decode_jpeg(_jpeg(app))
    assert image is not None
    for generation in range(1, MAX_STORED + 6):
        provider.put(1, generation, image)
    assert provider.count() == MAX_STORED
    provider.forget_older(1, MAX_STORED + 5)
    assert provider.count() == 1
    provider.clear()
    assert provider.count() == 0


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def _decoder(clock: Clock) -> Any:
    from hapanel.ui.stills import StillDecoder, StillsProvider

    return StillDecoder(StillsProvider(), clock)


def _deliver(app: Any, decoder: Any) -> None:
    assert decoder.wait(10000)
    app.processEvents()


def test_a_decoded_still_reaches_the_provider_and_tells_the_view(app: Any) -> None:
    from PySide6.QtCore import QSize

    clock = Clock()
    decoder = _decoder(clock)
    ready: list[tuple[int, int]] = []
    decoder.ready.connect(lambda slot, generation: ready.append((slot, generation)))
    assert decoder.submit(4, 7, _jpeg(app))
    _deliver(app, decoder)
    assert ready == [(4, 7)]
    assert not decoder._provider.requestImage("4/7", QSize(), QSize()).isNull()


def test_a_result_older_than_two_seconds_is_dropped(app: Any) -> None:
    clock = Clock()
    decoder = _decoder(clock)
    ready: list[tuple[int, int]] = []
    decoder.ready.connect(lambda slot, generation: ready.append((slot, generation)))
    assert decoder.submit(1, 1, _jpeg(app))
    assert decoder.wait(10000)
    clock.now += 2.5  # the result sat in the event queue too long
    app.processEvents()
    assert ready == [] and decoder._provider.count() == 0
    assert decoder.submit(1, 2, _jpeg(app))
    assert decoder.wait(10000)
    clock.now += 1.5  # inside the bound
    app.processEvents()
    assert ready == [(1, 2)]


def test_a_stale_generation_or_epoch_is_dropped(app: Any) -> None:
    from hapanel.ui.stills import StillResult, decode_jpeg

    clock = Clock()
    decoder = _decoder(clock)
    image = decode_jpeg(_jpeg(app))
    assert image is not None
    assert decoder.accept(StillResult(1, 6, 0, clock.now, image))
    assert not decoder.accept(StillResult(1, 5, 0, clock.now, image))  # older than the shown one
    assert decoder.accept(StillResult(2, 1, 0, clock.now, image))  # another slot is independent
    decoder.reset()  # a new tree renumbers the slots
    assert decoder._provider.count() == 0
    assert not decoder.accept(StillResult(1, 9, 0, clock.now, image))  # from the old epoch
    assert decoder.accept(StillResult(1, 9, 1, clock.now, image))
    assert not decoder.submit(1, 3, _jpeg(app))  # older than the newest accepted one


def test_a_failed_decode_keeps_the_last_good_image(app: Any) -> None:
    from PySide6.QtCore import QSize

    clock = Clock()
    decoder = _decoder(clock)
    assert decoder.submit(1, 1, _jpeg(app))
    _deliver(app, decoder)
    assert decoder.submit(1, 2, _png(app))  # bytes the engine should never have passed on
    _deliver(app, decoder)
    provider = decoder._provider
    assert not provider.requestImage("1/1", QSize(), QSize()).isNull()
    assert provider.requestImage("1/2", QSize(), QSize()).isNull()


def test_at_most_a_few_decodes_wait_at_once(app: Any) -> None:
    from hapanel.ui.stills import MAX_PENDING

    decoder = _decoder(Clock())
    data = _jpeg(app)
    taken = [decoder.submit(slot, 1, data) for slot in range(MAX_PENDING + 4)]
    assert taken.count(True) <= MAX_PENDING
    assert decoder.wait(10000)
    app.processEvents()


def _picture(slot: int = 3) -> PictureView:
    return PictureView(
        path="k0", type="picture", rect=Rect(0.0, 0.0, 100.0, 60.0), visible=True,
        interactive=False, style=ViewStyle("#242424", "#ffcc00", "#f0f0f0", "#b0b0b0"),
        slot=slot, generation=1, has_still=True, age_text="", name="Cam", state_text="Idle",
        show_name=True, show_state=True, allowlisted=True, icon_glyph="",
    )  # fmt: skip


def _frame(content: Content, tree: bool = False, stills: tuple[StillDelta, ...] = ()) -> UiFrame:
    layer = LayerView(content, False, False, "normal", False, None, "connected", None)
    view = _picture()
    return UiFrame(
        1, 0.0, layer, ConnView("connected", False, None), "h1" if tree else None,
        CardTree((view.path,), ("picture",), ("s",)) if tree else None, (), stills,
        (view,) if tree else (),
    )  # fmt: skip


def test_a_frame_decodes_its_stills_and_a_tree_or_a_layer_change_resets(app: Any) -> None:
    from hapanel.ui.view_root import ViewRoot

    decoder = _decoder(Clock())
    view_root = ViewRoot()
    decoder.ready.connect(view_root.set_still_ready)
    data = _jpeg(app)
    view_root.apply(_frame(Content.FULL, tree=True))
    proxy = view_root.proxy("k0")
    assert proxy.property("stillGeneration") == 0
    decoder.on_frame(_frame(Content.FULL, tree=True, stills=(StillDelta(3, 1, data, 0.0),)))
    _deliver(app, decoder)
    assert proxy.property("stillGeneration") == 1
    assert proxy.property("engineGeneration") == 1
    assert decoder._provider.count() == 1
    decoder.on_frame(_frame(Content.FULL, stills=(StillDelta(3, 1, None, 40.0),)))  # age only
    assert decoder._provider.count() == 1
    decoder.on_frame(_frame(Content.LIMITED))
    assert decoder._provider.count() == 0


def _glance_frame(stills: tuple[StillDelta, ...] = (), tree: bool = False) -> UiFrame:
    layer = LayerView(Content.FULL, False, False, "normal", False, None, "connected", None)
    view = PictureGlanceView(
        path="g0", type="picture_glance", rect=Rect(0.0, 0.0, 100.0, 60.0), visible=True,
        interactive=False, style=ViewStyle("#242424", "#ffcc00", "#f0f0f0", "#b0b0b0"),
        title="Yard", items=(), slot=5, generation=0, has_still=False, icon_glyph="",
    )  # fmt: skip
    return UiFrame(
        1, 0.0, layer, ConnView("connected", False, None), "h1" if tree else None,
        CardTree((view.path,), ("picture_glance",), ("s",)) if tree else None, (), stills,
        (view,) if tree else (),
    )  # fmt: skip


def test_a_picture_glance_gets_a_decoded_generation_and_a_refused_decode_never_reaches_it(
    app: Any,
) -> None:
    from hapanel.ui.view_root import ViewRoot

    decoder = _decoder(Clock())
    view_root = ViewRoot()
    decoder.ready.connect(view_root.set_still_ready)
    view_root.apply(_glance_frame(tree=True))
    proxy = view_root.proxy("g0")
    assert (proxy.property("cardType"), proxy.property("stillSlot")) == ("picture_glance", 5)
    assert proxy.property("stillGeneration") == 0
    # Bytes the decoder refuses: no ready signal, so the generation stays 0 (the area stays empty).
    decoder.on_frame(_glance_frame(stills=(StillDelta(5, 1, _png(app), 0.0),)))
    _deliver(app, decoder)
    assert proxy.property("stillGeneration") == 0
    decoder.on_frame(_glance_frame(stills=(StillDelta(5, 2, _jpeg(app), 0.0),)))
    _deliver(app, decoder)
    assert proxy.property("stillGeneration") == 2
    # A later refusal keeps the good image and generation.
    decoder.on_frame(_glance_frame(stills=(StillDelta(5, 3, _png(app), 0.0),)))
    _deliver(app, decoder)
    assert proxy.property("stillGeneration") == 2


def test_an_upload_may_be_a_png_and_a_camera_still_may_not(app: Any) -> None:
    from PySide6.QtCore import QSize

    from hapanel.ui.stills import MAX_SIDE, PNG_SIGNATURE, decode_upload

    image = decode_upload(_png(app))
    assert image is not None and (image.width(), image.height()) == (8, 6)
    assert decode_upload(_jpeg(app)) is not None
    assert decode_upload(_encode(app, "PNG", MAX_SIDE + 1, 1)) is None
    for bad in (PNG_SIGNATURE, PNG_SIGNATURE + _jpeg(app), b"GIF89a", _png(app)[:20], None):
        assert decode_upload(bad) is None

    decoder = _decoder(Clock())
    assert decoder.submit(1, 1, _png(app), upload=True)
    assert decoder.submit(2, 1, _png(app))
    _deliver(app, decoder)
    provider = decoder._provider
    assert not provider.requestImage("1/1", QSize(), QSize()).isNull()
    assert provider.requestImage("2/1", QSize(), QSize()).isNull()
