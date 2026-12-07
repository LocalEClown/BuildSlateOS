import QtQuick

Item {
    id: root
    property bool open: false
    signal closeRequested()

    property int focusedIdx: 0
    property string pendingAction: ""   // "" | "logout" | "suspend" | "reboot" | "poweroff"
    property string pendingTitle: ""
    property string pendingDetail: ""
    property int confirmIdx: 1          // 0 = Confirm, 1 = Cancel (default safe = Cancel)

    readonly property var actionsModel: shell.sessionMode
        ? [
            { id: "logout", title: "Log Out to Login Screen", sub: "Return to SDDM / GDM (switch to KDE Plasma anytime)", confirm: true, danger: false },
            { id: "restart_shell", title: "Restart BuildSlateOS Shell", sub: "Reload UI in place without closing the Wayland session", confirm: false, danger: false },
            { id: "suspend", title: "Sleep / Suspend", sub: "Put this PC into low-power sleep", confirm: true, danger: false },
            { id: "reboot", title: "Restart PC", sub: "Reboot the Linux system cleanly", confirm: true, danger: true },
            { id: "poweroff", title: "Shut Down PC", sub: "Power off this computer safely", confirm: true, danger: true },
            { id: "cancel", title: "Cancel", sub: "Return to BuildSlateOS (B / Esc)", confirm: false, danger: false }
        ]
        : [
            { id: "exit_window", title: "Exit BuildSlateOS Window", sub: "Close launcher window and return to Plasma desktop", confirm: false, danger: false },
            { id: "suspend", title: "Sleep / Suspend", sub: "Put this PC into low-power sleep", confirm: true, danger: false },
            { id: "reboot", title: "Restart PC", sub: "Reboot the Linux system cleanly", confirm: true, danger: true },
            { id: "poweroff", title: "Shut Down PC", sub: "Power off this computer safely", confirm: true, danger: true },
            { id: "cancel", title: "Cancel", sub: "Return to BuildSlateOS (B / Esc)", confirm: false, danger: false }
        ]

    visible: open
    anchors.fill: parent
    z: 92
    focus: visible

    onOpenChanged: {
        if (open) {
            focusedIdx = 0
            pendingAction = ""
            pendingTitle = ""
            pendingDetail = ""
            confirmIdx = 1
        }
    }

    function _selectAction(item) {
        if (!item || item.id === "cancel") {
            root.closeRequested()
            return
        }
        if (item.id === "exit_window") {
            shell.quitApp()
            return
        }
        if (item.id === "restart_shell") {
            shell.restartDesktopShell()
            return
        }
        if (item.confirm) {
            root.pendingAction = item.id
            root.pendingTitle = item.title
            root.pendingDetail = item.sub
            root.confirmIdx = 1
        }
    }

    function _confirmPending() {
        var act = root.pendingAction
        root.pendingAction = ""
        if (act === "logout") {
            shell.logoutDesktopSession()
        } else if (act === "suspend") {
            root.closeRequested()
            shell.performSystemPowerAction("suspend")
        } else if (act === "reboot") {
            shell.performSystemPowerAction("reboot")
        } else if (act === "poweroff") {
            shell.performSystemPowerAction("poweroff")
        }
    }

    function _handleNav(action) {
        if (root.pendingAction.length > 0) {
            if (action === "left") {
                root.confirmIdx = 0
            } else if (action === "right") {
                root.confirmIdx = 1
            } else if (action === "b") {
                root.pendingAction = ""
            } else if (action === "a") {
                if (root.confirmIdx === 0) {
                    root._confirmPending()
                } else {
                    root.pendingAction = ""
                }
            }
            return
        }

        var count = root.actionsModel.length
        if (action === "up") {
            root.focusedIdx = (root.focusedIdx + count - 1) % count
        } else if (action === "down") {
            root.focusedIdx = (root.focusedIdx + 1) % count
        } else if (action === "b") {
            root.closeRequested()
        } else if (action === "a") {
            root._selectAction(root.actionsModel[root.focusedIdx])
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

    Keys.onEscapePressed: root._handleNav("b")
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
        color: Qt.rgba(0.02, 0.03, 0.06, 0.84)
        MouseArea {
            anchors.fill: parent
            onClicked: {
                if (root.pendingAction.length > 0) {
                    root.pendingAction = ""
                } else {
                    root.closeRequested()
                }
            }
        }
    }

    Rectangle {
        anchors.centerIn: parent
        width: Math.min(parent.width - 64, 480)
        height: Math.min(parent.height - 64, mainCol.implicitHeight + 52)
        radius: 20
        color: shell.surfaceColor
        border.width: 2
        border.color: root.pendingAction.length > 0 ? "#f87171" : shell.accentColor

        MouseArea { anchors.fill: parent }

        Column {
            id: mainCol
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.margins: 26
            spacing: 14

            // Primary Power & Session Menu
            Column {
                visible: root.pendingAction.length === 0
                width: parent.width
                spacing: 12

                Column {
                    width: parent.width
                    spacing: 4

                    Text {
                        text: shell.sessionMode ? "BUILDSLATEOS NATIVE DESKTOP SESSION" : "POWER & SESSION"
                        color: shell.accentColor
                        font.pixelSize: 11
                        font.weight: Font.Bold
                        font.letterSpacing: 1.2
                    }

                    Text {
                        text: shell.productName + " Power Menu"
                        color: shell.fgColor
                        font.pixelSize: 22
                        font.weight: Font.Bold
                    }
                }

                Column {
                    width: parent.width
                    spacing: 8

                    Repeater {
                        model: root.actionsModel

                        delegate: Rectangle {
                            required property var modelData
                            required property int index
                            readonly property bool focused: root.focusedIdx === index
                            width: parent.width
                            height: 54
                            radius: 12
                            color: focused
                                   ? (modelData.danger ? "#ef4444" : shell.accentColor)
                                   : (modelData.danger ? "#22ef4444" : shell.glassColor)
                            border.width: focused ? 2 : 1
                            border.color: focused
                                          ? "#ffffff"
                                          : (modelData.danger ? "#66f87171" : shell.glassBorderColor)

                            Column {
                                anchors.verticalCenter: parent.verticalCenter
                                anchors.left: parent.left
                                anchors.right: parent.right
                                anchors.margins: 14
                                spacing: 2

                                Text {
                                    text: modelData.title
                                    color: focused ? (modelData.danger ? "#ffffff" : "#090c12") : shell.fgColor
                                    font.pixelSize: 14
                                    font.weight: Font.Bold
                                }

                                Text {
                                    width: parent.width
                                    text: modelData.sub
                                    color: focused ? (modelData.danger ? "#fee2e2" : "#1e293b") : shell.fg2Color
                                    font.pixelSize: 11
                                    elide: Text.ElideRight
                                }
                            }

                            MouseArea {
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onEntered: root.focusedIdx = index
                                onClicked: root._selectAction(modelData)
                            }
                        }
                    }
                }
            }

            // Mandatory Two-Step Confirmation View
            Column {
                visible: root.pendingAction.length > 0
                width: parent.width
                spacing: 14

                Text {
                    width: parent.width
                    text: "Confirm: " + root.pendingTitle + "?"
                    color: shell.fgColor
                    font.pixelSize: 22
                    font.weight: Font.Bold
                    wrapMode: Text.WordWrap
                }

                Text {
                    width: parent.width
                    text: root.pendingDetail + ". Any unsaved work in running games or apps should be saved first."
                    color: shell.fg2Color
                    font.pixelSize: 13
                    wrapMode: Text.WordWrap
                }

                Row {
                    spacing: 12

                    Rectangle {
                        height: 44
                        width: confTxt.implicitWidth + 30
                        radius: 11
                        color: root.confirmIdx === 0 ? "#ef4444" : "#33ef4444"
                        border.width: root.confirmIdx === 0 ? 2 : 1
                        border.color: root.confirmIdx === 0 ? "#ffffff" : "#f87171"

                        Text {
                            id: confTxt
                            anchors.centerIn: parent
                            text: "Yes, " + root.pendingTitle + " (A)"
                            color: "#ffffff"
                            font.pixelSize: 13
                            font.weight: Font.Bold
                        }

                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                root.confirmIdx = 0
                                root._confirmPending()
                            }
                        }
                    }

                    Rectangle {
                        height: 44
                        width: 126
                        radius: 11
                        color: root.confirmIdx === 1 ? shell.accentColor : shell.glassColor
                        border.width: root.confirmIdx === 1 ? 2 : 1
                        border.color: root.confirmIdx === 1 ? "#ffffff" : shell.glassBorderColor

                        Text {
                            anchors.centerIn: parent
                            text: "Cancel (B)"
                            color: root.confirmIdx === 1 ? "#090c12" : shell.fgColor
                            font.pixelSize: 13
                            font.weight: Font.Bold
                        }

                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: root.pendingAction = ""
                        }
                    }
                }
            }
        }
    }
}
