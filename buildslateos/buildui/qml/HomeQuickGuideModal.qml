import QtQuick

Item {
    id: root
    property bool open: false
    property int focusedIdx: 0 // 0: Resume, 1: Controller Settings, 2: Controller Diagnostics, 3: Exit Window
    signal closeRequested()
    signal openDiagnosticsRequested()
    signal openControllerSettingsRequested()
    signal exitRequested()

    visible: open
    anchors.fill: parent
    z: 88
    focus: visible

    onOpenChanged: {
        if (open) {
            focusedIdx = 0
        }
    }

    function _activate(idx) {
        if (idx === 0) {
            root.closeRequested()
        } else if (idx === 1) {
            root.closeRequested()
            root.openControllerSettingsRequested()
        } else if (idx === 2) {
            root.closeRequested()
            root.openDiagnosticsRequested()
        } else {
            root.closeRequested()
            root.exitRequested()
        }
    }

    function _handleNav(action) {
        if (action === "up") {
            root.focusedIdx = (root.focusedIdx + 3) % 4
        } else if (action === "down") {
            root.focusedIdx = (root.focusedIdx + 1) % 4
        } else if (action === "b") {
            root.closeRequested()
        } else if (action === "a") {
            root._activate(root.focusedIdx)
        }
    }

    Connections {
        target: shell
        function onPadAction(action) {
            if (!root.open)
                return
            root._handleNav(action)
        }
    }

    Keys.onEscapePressed: root.closeRequested()
    Keys.onPressed: function(event) {
        if (event.key === Qt.Key_Up) {
            root._handleNav("up")
            event.accepted = true
        } else if (event.key === Qt.Key_Down) {
            root._handleNav("down")
            event.accepted = true
        } else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space) {
            root._handleNav("a")
            event.accepted = true
        } else if (event.key === Qt.Key_Backspace) {
            root._handleNav("b")
            event.accepted = true
        }
    }

    Rectangle {
        anchors.fill: parent
        color: Qt.rgba(0.03, 0.04, 0.07, 0.72)
        MouseArea {
            anchors.fill: parent
            onClicked: root.closeRequested()
        }
    }

    Rectangle {
        id: drawer
        anchors.top: parent.top
        anchors.bottom: parent.bottom
        anchors.right: parent.right
        anchors.margins: 28
        width: Math.min(parent.width * 0.38, 460)
        radius: 22
        color: "#f2111622"
        border.width: 2
        border.color: shell.accentColor

        MouseArea { anchors.fill: parent }

        Column {
            anchors.fill: parent
            anchors.margins: 26
            spacing: 16

            Text {
                text: "BUILDSLATEOS QUICK GUIDE (HOME STUB)"
                color: shell.accentColor
                font.pixelSize: 11
                font.weight: Font.Bold
                font.letterSpacing: 1.3
            }

            Column {
                width: parent.width
                spacing: 4

                Text {
                    text: shell.productName + " Home"
                    color: "#f8fafc"
                    font.pixelSize: 24
                    font.weight: Font.Bold
                }

                Text {
                    width: parent.width
                    text: "Full Phase 4 Quick Guide arrives later. Guide Chord: " + shell.guideChordLabel
                          + "  \u00b7  Fallback: " + (shell.fallbackEnabled ? shell.fallbackChordLabel : "Disabled")
                    color: "#94a3b8"
                    font.pixelSize: 12
                    wrapMode: Text.WordWrap
                }
            }

            Column {
                width: parent.width
                spacing: 10

                Repeater {
                    model: [
                        { idx: 0, title: "Resume Launcher", sub: "Return to home carousel (B / Esc)" },
                        { idx: 1, title: "Controller Settings", sub: "Remap buttons, Guide chord, 8BitDo Nintendo mode, Hold-Select" },
                        { idx: 2, title: "Controller Diagnostics", sub: "Inspect evdev nodes, BTN_MODE events & Steam Virtual Pad" },
                        { idx: 3, title: "Exit BuildSlateOS", sub: "Close launcher window cleanly" }
                    ]

                    delegate: Rectangle {
                        required property var modelData
                        readonly property bool focused: root.focusedIdx === modelData.idx
                        width: drawer.width - 52
                        height: 62
                        radius: 14
                        color: focused ? shell.accentColor : "#16ffffff"
                        border.width: focused ? 2 : 1
                        border.color: focused ? "#ffffff" : "#26ffffff"

                        Column {
                            anchors.verticalCenter: parent.verticalCenter
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.margins: 14
                            spacing: 2

                            Text {
                                text: modelData.title
                                color: focused ? "#090c12" : "#f8fafc"
                                font.pixelSize: 15
                                font.weight: Font.Bold
                            }
                            Text {
                                width: parent.width
                                text: modelData.sub
                                color: focused ? "#1e293b" : "#94a3b8"
                                font.pixelSize: 11
                                elide: Text.ElideRight
                            }
                        }

                        MouseArea {
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onEntered: root.focusedIdx = modelData.idx
                            onClicked: root._activate(modelData.idx)
                        }
                    }
                }
            }
        }
    }
}
