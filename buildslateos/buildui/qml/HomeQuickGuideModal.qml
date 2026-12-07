import QtQuick

Item {
    id: root
    property bool open: false
    property int focusedIdx: 0 // 0: Resume, 1: System Controls, 2: Controller Settings, 3: Controller Diagnostics, 4: Desktop Session, 5: Power & Session Menu
    signal closeRequested()
    signal openSystemControlRequested()
    signal openControllerSettingsRequested()
    signal openDiagnosticsRequested()
    signal openDesktopSessionRequested()
    signal exitRequested()

    visible: open
    anchors.fill: parent
    z: 88
    focus: visible

    onOpenChanged: {
        if (open) {
            focusedIdx = 0
            shell.refreshSystemState()
            shell.refreshDesktopSessionStatus()
        }
    }

    function _activate(idx) {
        if (idx === 0) {
            root.closeRequested()
        } else if (idx === 1) {
            root.closeRequested()
            root.openSystemControlRequested()
        } else if (idx === 2) {
            root.closeRequested()
            root.openControllerSettingsRequested()
        } else if (idx === 3) {
            root.closeRequested()
            root.openDiagnosticsRequested()
        } else if (idx === 4) {
            root.closeRequested()
            root.openDesktopSessionRequested()
        } else {
            root.closeRequested()
            root.exitRequested()
        }
    }

    function _handleNav(action) {
        if (action === "up") {
            root.focusedIdx = (root.focusedIdx + 5) % 6
        } else if (action === "down") {
            root.focusedIdx = (root.focusedIdx + 1) % 6
        } else if (action === "left") {
            shell.adjustSystemVolume(-5)
        } else if (action === "right") {
            shell.adjustSystemVolume(5)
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
        } else if (event.key === Qt.Key_Left) {
            root._handleNav("left")
            event.accepted = true
        } else if (event.key === Qt.Key_Right) {
            root._handleNav("right")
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
        width: Math.min(parent.width * 0.40, 480)
        radius: 22
        color: "#f2111622"
        border.width: 2
        border.color: shell.accentColor

        MouseArea { anchors.fill: parent }

        Column {
            anchors.fill: parent
            anchors.margins: 24
            spacing: 14

            Text {
                text: shell.sessionMode ? "BUILDSLATEOS NATIVE DE QUICK GUIDE" : "BUILDSLATEOS QUICK GUIDE"
                color: shell.accentColor
                font.pixelSize: 11
                font.weight: Font.Bold
                font.letterSpacing: 1.3
            }

            Column {
                width: parent.width
                spacing: 4

                Text {
                    text: shell.productName + (shell.sessionMode ? " Desktop" : " Home")
                    color: "#f8fafc"
                    font.pixelSize: 24
                    font.weight: Font.Bold
                }

                Text {
                    width: parent.width
                    text: "Guide Chord: " + shell.guideChordLabel
                          + "  \u00b7  Fallback: " + (shell.fallbackEnabled ? shell.fallbackChordLabel : "Disabled")
                    color: "#94a3b8"
                    font.pixelSize: 12
                    wrapMode: Text.WordWrap
                }
            }

            // Live OS Hardware Status Strip (Left / Right adjusts Master Volume immediately)
            Rectangle {
                width: parent.width
                height: statusCol.implicitHeight + 20
                radius: 14
                color: "#1a0b1220"
                border.width: 1
                border.color: "#2c6ee7ff"

                Column {
                    id: statusCol
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: 10
                    spacing: 4

                    Text {
                        width: parent.width
                        text: "Volume: " + (shell.sysMuted ? "Muted" : (shell.sysVolume + "%"))
                              + "  (\u2190/\u2192 adjust)"
                              + (shell.sysBatteryPresent ? ("  \u00b7  Battery: " + shell.sysBatteryPercent + "%" + (shell.sysBatteryCharging ? " \u26a1" : "")) : "")
                        color: "#f8fafc"
                        font.pixelSize: 12
                        font.weight: Font.DemiBold
                        elide: Text.ElideRight
                    }

                    Text {
                        width: parent.width
                        text: shell.sysNetworkSummary + "  \u00b7  " + shell.sysBtSummary
                        color: "#94a3b8"
                        font.pixelSize: 11
                        elide: Text.ElideRight
                    }
                }
            }

            Column {
                width: parent.width
                spacing: 9

                Repeater {
                    model: [
                        { idx: 0, title: "Resume BuildSlateOS", sub: "Return to home carousel (B / Esc)" },
                        { idx: 1, title: "System Controls (Audio, Wi-Fi, Bluetooth)", sub: "Volume, PipeWire outputs, brightness, network & Bluetooth" },
                        { idx: 2, title: "Controller Settings", sub: "Remap buttons, Guide chord, 8BitDo Nintendo mode, Hold-Select" },
                        { idx: 3, title: "Controller Diagnostics", sub: "Inspect evdev nodes, BTN_MODE events & Steam Virtual Pad" },
                        { idx: 4, title: "Desktop Environment Session", sub: shell.deSessionSummary },
                        { idx: 5, title: "Power & Session Menu", sub: shell.sessionMode ? "Log Out to SDDM/Plasma, Restart Shell, Sleep, Reboot, Shut Down" : "Exit Window, Sleep, Restart PC, or Shut Down" }
                    ]

                    delegate: Rectangle {
                        required property var modelData
                        readonly property bool focused: root.focusedIdx === modelData.idx
                        width: drawer.width - 48
                        height: 58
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
                                font.pixelSize: 14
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
