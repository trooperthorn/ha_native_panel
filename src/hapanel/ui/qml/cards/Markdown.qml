import QtQuick

// A markdown card: an optional title and the tokenized blocks of `card.blocks`, each drawn as a
// Flow of word-level Text items. Every Text is Text.PlainText: no rich-text, HTML or markdown
// parser ever sees HA or config text, so tags, images and links show literally. Bold, italic and
// the monospace code font are flags on the single word. A word "\n" is a line break. The card is
// inert (no touch handler). `errorText` is the engine's fixed line, never the server's text.
// `card` is a CardProxy. A centred block is centred as a whole by its widest line (a wrapped
// block, or one with line breaks, keeps its lines left-aligned inside it), because per-line
// centring would need a rich-text layout. The one regex test (`/ $/`) and `slice` only strip the
// word's trailing space. Pixel sizes the design does not give are UNVERIFIED.
// `heightMeasured(path, width, height)` reports the card height the content needs (the body's
// implicit height plus the top padding twice) for the width the engine gave the card, in logical
// pixels; the main view hands it to the reporter, which gates it and sends it to the engine.
Rectangle {
    id: root

    property QtObject card: null
    property bool stale: false  // set by the main view; a small mark while the data is stale
    signal heightMeasured(string path, real width, real height)
    // Pixel values the design does not give (UNVERIFIED against a browser dump).
    readonly property real sidePadding: 12
    readonly property real topPadding: 8
    readonly property real blockSpacing: 6
    readonly property real indentStep: 16
    readonly property real markerWidth: 18
    readonly property real titleSize: 16
    readonly property real textSize: 14
    readonly property real h1Size: 24
    readonly property real h2Size: 20
    readonly property real h3Size: 17
    readonly property real spaceWidth: 4
    readonly property real markSize: 6
    readonly property real markMargin: 2
    readonly property color markColor: "#ffcc00"
    readonly property string codeFamily: "monospace"
    readonly property bool templateStale: card ? card.templateStale : false

    // The card height the content needs; `wanted` changing, or the card's width changing, is the
    // measurement (written without a dotted call: a card file calls no method on any object).
    readonly property real wanted: body.implicitHeight + 2 * topPadding

    onWantedChanged: if (card && width > 0) heightMeasured(card.path, width, wanted)
    onWidthChanged: if (card && width > 0) heightMeasured(card.path, width, wanted)

    objectName: card ? "card:" + card.path : "card"
    x: card ? card.rect.x : 0
    y: card ? card.rect.y : 0
    width: card ? card.rect.width : 0
    height: card ? card.rect.height : 0
    visible: card ? card.visible : false
    color: card ? card.background : "transparent"
    clip: true

    Text {
        id: bodyProbe  // only reads the default font family back for the non-code words

        visible: false
        text: ""
        textFormat: Text.PlainText
    }

    Column {
        id: body

        objectName: "markdownBody"
        x: root.sidePadding
        y: root.topPadding
        width: Math.max(0, root.width - 2 * root.sidePadding)
        spacing: root.blockSpacing

        Text {
            objectName: "titleText"
            width: parent.width
            visible: text !== ""
            text: root.card ? root.card.title : ""
            color: root.card ? root.card.nameColor : "transparent"
            font.pixelSize: root.titleSize
            font.bold: true
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
        }

        Repeater {
            model: root.card ? root.card.blocks : []

            Item {
                id: blockItem

                property var block: modelData
                property real lineMax: 0  // the widest line seen so far, breaks excluded
                readonly property real indent: block.depth * root.indentStep
                readonly property bool isCode: block.kind === "code"
                readonly property real wordSize: block.kind === "h1" ? root.h1Size
                    : block.kind === "h2" ? root.h2Size
                    : block.kind === "h3" ? root.h3Size : root.textSize

                objectName: "mdBlock"
                width: parent.width
                height: Math.max(flow.height, markerText.visible ? markerText.implicitHeight : 0)

                Text {
                    id: markerText

                    objectName: "mdMarker"
                    x: blockItem.indent
                    visible: blockItem.block.marker !== ""
                    width: root.markerWidth
                    text: blockItem.block.marker
                    color: root.card ? root.card.stateColor : "transparent"
                    font.pixelSize: root.textSize
                    textFormat: Text.PlainText
                }

                Item {
                    id: slot

                    x: blockItem.indent + (markerText.visible ? root.markerWidth : 0)
                    width: Math.max(0, blockItem.width - x)
                    height: flow.height

                    Flow {
                        id: flow

                        objectName: "mdFlow"
                        x: blockItem.block.align === "center"
                            ? Math.max(0, (slot.width - blockItem.lineMax) / 2) : 0
                        width: slot.width

                        Repeater {
                            model: blockItem.block.words

                            Text {
                                readonly property bool isBreak: modelData.text === "\n"
                                readonly property bool emptyLine: isBreak && index > 0
                                    && blockItem.block.words.slice(index - 1, index).some(w => w.text === "\n")
                                readonly property bool hasSpace: !isBreak
                                    && modelData.text.length > 1 && / $/.test(modelData.text)

                                function noteRight() {
                                    if (!isBreak) {
                                        blockItem.lineMax = Math.max(blockItem.lineMax, x + width)
                                    }
                                }

                                objectName: "mdWord"
                                onXChanged: noteRight()
                                onWidthChanged: noteRight()
                                Component.onCompleted: noteRight()
                                // A break is a line-wide item, almost flat: a Flow skips an item of no
                                // height. A break after a break is an empty line.
                                width: isBreak ? flow.width : implicitWidth
                                height: isBreak && !emptyLine ? 0.01 : implicitHeight
                                text: isBreak ? "" : (hasSpace
                                    ? modelData.text.slice(0, modelData.text.length - 1)
                                    : modelData.text)
                                rightPadding: hasSpace ? root.spaceWidth : 0
                                color: root.card ? root.card.nameColor : "transparent"
                                font.pixelSize: blockItem.wordSize
                                font.bold: modelData.bold || blockItem.block.kind === "h1"
                                    || blockItem.block.kind === "h2"
                                    || blockItem.block.kind === "h3"
                                font.italic: modelData.italic
                                font.family: modelData.code || blockItem.isCode
                                    ? root.codeFamily : bodyProbe.font.family
                                textFormat: Text.PlainText
                            }
                        }
                    }
                }
            }
        }

        Text {
            objectName: "errorLine"
            width: parent.width
            visible: text !== ""
            text: root.card ? root.card.errorText : ""
            color: root.card ? root.card.stateColor : "transparent"
            font.pixelSize: root.textSize
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
        }
    }

    Rectangle {
        objectName: "staleMark"
        anchors.top: parent.top
        anchors.right: parent.right
        anchors.margins: root.markMargin
        width: root.markSize
        height: root.markSize
        radius: root.markSize / 2
        color: root.markColor
        visible: root.stale || root.templateStale
    }
}
