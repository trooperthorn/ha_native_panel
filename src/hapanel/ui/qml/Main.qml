import QtQuick

// The root window. One Loader per screen kind, each with a literal sourceComponent; exactly one
// is active, chosen by layerModel.screen, which comes from the engine's layer and never from QML.
// The main Loader is active only in FULL; leaving FULL destroys the main view and every card.
Window {
    id: root

    visible: true
    width: 1280
    height: 800
    color: "black"
    title: "hapanel"

    // Dark: nothing of the panel is drawn. Opacity and not visible, because the main view measures
    // its cards by their visibility and would lose its scroll position.
    Item {
        objectName: "screen"
        anchors.fill: parent
        opacity: power.dark ? 0 : 1

        Loader {
            objectName: "mainLoader"
            anchors.fill: parent
            anchors.topMargin: overrideLoader.active ? 72 : 0
            active: layerModel.screen === "main"
            sourceComponent: Component {
                MainView {
                    cards: viewRoot
                    reporter: viewportReporter
                    actions: actionPort
                    // A question, an information panel or a pop-up takes every touch.
                    enabled: !actionPort.modal && !popupPort.shown
                    reconnectText: layerModel.reconnectText
                    notices: layerModel.notices
                    dataStale: layerModel.stale
                    // A full-size pop-up covers all of it.
                    lit: !power.dark && !(popupPort.shown && popupPort.wide)
                }
            }
        }

        Loader {
            id: overrideLoader

            objectName: "overrideLoader"
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            active: layerModel.screen === "main" && layerModel.consoleText === "owner_override"
            sourceComponent: Component {
                OverrideBar {
                    message: layerModel.overrideText
                    enabled: !actionPort.modal && !popupPort.shown
                    onEnded: actionPort.endOverride()
                }
            }
        }

        Loader {
            objectName: "popupLoader"
            anchors.fill: parent
            active: layerModel.screen === "main" && popupPort.shown
            sourceComponent: Component {
                PopupPanel {
                    port: popupPort
                    enabled: !actionPort.modal
                    reconnectText: layerModel.reconnectText
                    dataStale: layerModel.stale
                    lit: !power.dark
                }
            }
        }

        // Only over the main view: the engine drops its dialog when that view goes, and so does this.
        Loader {
            objectName: "dialogLoader"
            anchors.fill: parent
            active: layerModel.screen === "main" && actionPort.kind !== ""
            sourceComponent: Component {
                ActionDialog {
                    port: actionPort
                }
            }
        }

        Loader {
            objectName: "limitedLoader"
            anchors.fill: parent
            active: layerModel.screen === "limited"
            sourceComponent: Component {
                LimitedScreen {
                    clockText: layerModel.clockText
                    dateText: layerModel.dateText
                    connLine: layerModel.connLine
                    consoleText: layerModel.consoleText
                }
            }
        }

        Loader {
            objectName: "lockedLoader"
            anchors.fill: parent
            active: layerModel.screen === "locked"
            sourceComponent: Component {
                LockedScreen {
                    threat: layerModel.lockedKind === "threat"
                    threatTest: layerModel.threatTest
                    note: layerModel.lockedNote
                    keypad: actionPort.keypad
                    notice: actionPort.kind === "notice" ? actionPort.title : ""
                    onCodeEntered: (code) => actionPort.enterAlarmCode(code)
                }
            }
        }

        Loader {
            objectName: "nodataLoader"
            anchors.fill: parent
            active: layerModel.screen === "nodata"
            sourceComponent: Component {
                NoDataScreen {
                    kind: layerModel.noDataKind
                }
            }
        }
    }
}
