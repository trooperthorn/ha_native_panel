import QtQuick

// A calendar week list card: the optional title, then the engine's rows of `card.calendarRows`
// (a day heading with the weekday left and the date right, today's highlighted, or an event with
// its time, a colour dot, its summary and its location; past days are dimmed), the
// fixed error line (drawn right under the title, before the rows, so a clipped card never hides
// it) and the fixed empty text. Every Text is Text.PlainText, one line and elided:
// Home Assistant text never meets a markup parser and no link is ever loaded. The card is inert
// (no touch handler). `card` is a CardProxy; `calendarError` and `emptyText` are the engine's
// fixed words, never the server's text. Pixel sizes the design does not give are UNVERIFIED.
// `heightMeasured(path, width, height)` reports the card height the content needs (the body's
// implicit height plus the top padding twice) for the width the engine gave the card, in logical
// pixels, as Markdown.qml does; the main view hands it to the reporter.
Rectangle {
    id: root

    property QtObject card: null
    property bool stale: false  // set by the main view; a small mark while the data is stale
    signal heightMeasured(string path, real width, real height)
    // Pixel values the design does not give (UNVERIFIED against a browser dump).
    readonly property real sidePadding: 12
    readonly property real topPadding: 8
    readonly property real rowSpacing: 6
    readonly property real dayHeight: 28
    readonly property real bandPadding: 8
    readonly property real bandRadius: 6
    readonly property real bandOpacity: 0.12
    readonly property real todayOpacity: 0.45
    readonly property real pastOpacity: 0.5
    readonly property real timeWidth: 124  // fits "10:00 AM - 11:30 AM"
    readonly property real dotSize: 10
    readonly property real dotGap: 8
    readonly property real titleSize: 16
    readonly property real dayTextSize: 14
    readonly property real eventTextSize: 14
    readonly property real detailTextSize: 12
    readonly property real markSize: 6
    readonly property real markMargin: 2
    readonly property color markColor: "#ffcc00"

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

    Column {
        id: body

        objectName: "calendarBody"
        x: root.sidePadding
        y: root.topPadding
        width: Math.max(0, root.width - 2 * root.sidePadding)
        spacing: root.rowSpacing

        Text {
            objectName: "titleText"
            width: parent.width
            visible: text !== ""
            text: root.card ? root.card.title : ""
            color: root.card ? root.card.nameColor : "transparent"
            font.pixelSize: root.titleSize
            font.bold: true
            elide: Text.ElideRight
            maximumLineCount: 1
            textFormat: Text.PlainText
        }

        Text {
            objectName: "errorLine"
            width: parent.width
            visible: text !== ""
            text: root.card ? root.card.calendarError : ""
            color: root.card ? root.card.stateColor : "transparent"
            font.pixelSize: root.eventTextSize
            elide: Text.ElideRight
            maximumLineCount: 1
            textFormat: Text.PlainText
        }

        Repeater {
            model: root.card ? root.card.calendarRows : []

            Item {
                id: rowItem

                property var row: modelData
                readonly property bool isDay: row.kind === "day"
                readonly property bool isToday: row.when === "today"

                objectName: isDay ? "calendarDay" : "calendarEvent"
                width: body.width
                height: isDay ? root.dayHeight : eventColumn.implicitHeight
                opacity: row.when === "past" ? root.pastOpacity : 1

                Rectangle {
                    objectName: "dayBand"
                    visible: rowItem.isDay
                    anchors.fill: parent
                    radius: root.bandRadius
                    color: root.card ? (rowItem.isToday ? root.card.iconColor : root.card.stateColor) : "transparent"
                    opacity: rowItem.isToday ? root.todayOpacity : root.bandOpacity
                }

                Text {
                    objectName: "dayText"
                    visible: rowItem.isDay
                    x: root.bandPadding
                    width: Math.max(0, parent.width - dayDate.width - 3 * root.bandPadding)
                    height: root.dayHeight
                    text: rowItem.isDay ? rowItem.row.text : ""
                    color: root.card ? root.card.nameColor : "transparent"
                    font.pixelSize: root.dayTextSize
                    font.bold: true
                    verticalAlignment: Text.AlignVCenter
                    elide: Text.ElideRight
                    maximumLineCount: 1
                    textFormat: Text.PlainText
                }

                Text {
                    id: dayDate

                    objectName: "dayDate"
                    visible: rowItem.isDay
                    x: parent.width - width - root.bandPadding
                    height: root.dayHeight
                    text: rowItem.isDay ? rowItem.row.timeText : ""
                    color: root.card ? root.card.nameColor : "transparent"
                    font.pixelSize: root.dayTextSize
                    verticalAlignment: Text.AlignVCenter
                    maximumLineCount: 1
                    textFormat: Text.PlainText
                }

                Text {
                    objectName: "eventTime"
                    visible: !rowItem.isDay
                    x: root.bandPadding
                    width: root.timeWidth
                    height: eventText.height
                    text: rowItem.isDay ? "" : rowItem.row.timeText
                    color: root.card ? root.card.stateColor : "transparent"
                    font.pixelSize: root.detailTextSize
                    verticalAlignment: Text.AlignVCenter
                    elide: Text.ElideRight
                    maximumLineCount: 1
                    textFormat: Text.PlainText
                }

                Rectangle {
                    objectName: "colorDot"
                    visible: !rowItem.isDay
                    x: root.bandPadding + root.timeWidth + root.dotGap
                    y: (eventText.height - height) / 2
                    width: root.dotSize
                    height: root.dotSize
                    radius: root.dotSize / 2
                    color: rowItem.isDay ? "transparent" : rowItem.row.color
                }

                Column {
                    id: eventColumn

                    x: root.bandPadding + root.timeWidth + 2 * root.dotGap + root.dotSize
                    width: Math.max(0, parent.width - x)
                    visible: !rowItem.isDay

                    Text {
                        id: eventText

                        objectName: "eventText"
                        width: parent.width
                        text: rowItem.isDay ? "" : rowItem.row.text
                        color: root.card ? root.card.nameColor : "transparent"
                        font.pixelSize: root.eventTextSize
                        elide: Text.ElideRight
                        maximumLineCount: 1
                        textFormat: Text.PlainText
                    }

                    Text {
                        objectName: "eventLocation"
                        width: parent.width
                        visible: text !== ""
                        text: rowItem.isDay ? "" : rowItem.row.location
                        color: root.card ? root.card.stateColor : "transparent"
                        font.pixelSize: root.detailTextSize
                        elide: Text.ElideRight
                        maximumLineCount: 1
                        textFormat: Text.PlainText
                    }
                }
            }
        }

        Text {
            objectName: "emptyLine"
            width: parent.width
            visible: text !== ""
            text: root.card ? root.card.emptyText : ""
            color: root.card ? root.card.stateColor : "transparent"
            font.pixelSize: root.eventTextSize
            elide: Text.ElideRight
            maximumLineCount: 1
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
        visible: root.stale
    }
}
