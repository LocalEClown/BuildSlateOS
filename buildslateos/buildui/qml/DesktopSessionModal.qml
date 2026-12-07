import QtQuick

Item {
    id: root
    visible: shell.deModalOpen
    anchors.fill: parent
    z: 95
    focus: visible

    property int focusIdx: 0 // 0 = Install/Reinstall, 1 = Uninstall (when installed) or Close, 2 = Close

    onVisibleChanged: {
        if (visible) {
            focusIdx = 0
            shell.refreshDesktopSessionStatus()
        }
    }

    function _buttonCount() {
        return shell.deSessionInstalled ? 3 : 2
    }

    function _activate(idx) {
        if (shell.deInstallBusy)
            return
        if (idx === 0) {
            shell.installDesktopSession()
        } else if (shell.deSessionInstalled && idx === 1) {
            shell.uninstallDesktopSession()
        } else {
            shell.closeDesktopSessionModal()
        }
    }

    function _handleNav(action) {
        if (shell.deInstallBusy)
            return
        var cnt = root._buttonCount()
        if (action === "left") {
            root.focusIdx = (root.focusIdx + cnt - 1) % cnt
        } else if (action === "right") {
            root.focusIdx = (root.focusIdx + 1) % cnt
        } else if (action === "b") {
            shell.closeDesktopSessionModal()
        } else if (action === "a") {
            root._activate(root.focusIdx)
        }
    }

    Connections {
        target: shell
        function onPadAction(action) {
            if (!root.visible)
                return
            root._handleNav(action)
        }
    }

    Keys.onEscapePressed: {
        if (!shell.deInstallBusy)
            shell.closeDesktopSessionModal()
    }
    Keys.onLeftPressed: root._handleNav("left")
    Keys.onRightPressed: root._handleNav("right")
    Keys.onReturnPressed: root._handleNav("a")
    Keys.onEnterPressed: root._handleNav("a")
    Keys.onSpacePressed: root._handleNav("a")

    Rectangle {
        anchors.fill: parent
        color: Qt.rgba(0.02, 0.03, 0.06, 0.86)
        MouseArea {
            anchors.fill: parent
            onClicked: {
                if (!shell.deInstallBusy)
                    shell.closeDesktopSessionModal()
            }
        }
    }

    Rectangle {
        anchors.centerIn: parent
        width: Math.min(parent.width - 64, 660)
        height: Math.min(parent.height - 64, deCol.implicitHeight + 52)
        radius: 20
        color: shell.surfaceColor
        border.width: 2
        border.color: shell.accentColor

        MouseArea { anchors.fill: parent }

        Column {
            id: deCol
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.margins: 26
            spacing: 14

            Column {
                width: parent.width
                spacing: 4

                Text {
                    text: "NATIVE LINUX DESKTOP ENVIRONMENT (WAYLAND SESSION)"
                    color: shell.accentColor
                    font.pixelSize: 11
                    font.weight: Font.Bold
                    font.letterSpacing: 1.2
                }

                Text {
                    text: "Install BuildSlateOS as a Login Desktop Session"
                    color: shell.fgColor
                    font.pixelSize: 22
                    font.weight: Font.Bold
                    wrapMode: Text.WordWrap
                    width: parent.width
                }
            }

            Rectangle {
                width: parent.width
                height: statCol.implicitHeight + 24
                radius: 14
                color: shell.baseColor
                border.width: 1
                border.color: shell.sessionMode ? "#4ade80" : shell.glassBorderColor

                Column {
                    id: statCol
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: 12
                    spacing: 6

                    Text {
                        width: parent.width
                        text: "Status: " + shell.deSessionSummary
                        color: shell.sessionMode ? "#4ade80" : shell.fgColor
                        font.pixelSize: 13
                        font.weight: Font.Bold
                        wrapMode: Text.WordWrap
                    }

                    Text {
                        width: parent.width
                        text: "Compositor: " + (shell.deCompositorName.length > 0 ? shell.deCompositorName : "None found")
                              + "   \u00b7   Display Manager: " + shell.deDisplayManager
                        color: shell.fg2Color
                        font.pixelSize: 12
                    }

                    Text {
                        width: parent.width
                        text: "Exact system files managed (KDE Plasma is NOT modified or removed):\n"
                              + (shell.deSessionFiles ? shell.deSessionFiles.join("\n") : "")
                        color: shell.fg2Color
                        font.family: "monospace"
                        font.pixelSize: 10
                        wrapMode: Text.WrapAnywhere
                    }
                }
            }

            Text {
                width: parent.width
                text: "Once installed, log out and choose 'BuildSlateOS' in your " + shell.deDisplayManager
                      + " login screen session picker. Inside BuildSlateOS, use Power -> Log Out anytime to switch right back to KDE Plasma."
                color: shell.fg2Color
                font.pixelSize: 12
                wrapMode: Text.WordWrap
            }

            Text {
                visible: shell.deActionMessage.length > 0
                width: parent.width
                text: shell.deActionMessage
                color: shell.accentColor
                font.pixelSize: 12
                font.weight: Font.DemiBold
                wrapMode: Text.WordWrap
            }

            Row {
                spacing: 12

                Rectangle {
                    height: 42
                    width: instTxt.implicitWidth + 28
                    radius: 11
                    color: root.focusIdx === 0 ? shell.accentColor : shell.glassColor
                    border.width: root.focusIdx === 0 ? 2 : 1
                    border.color: root.focusIdx === 0 ? "#ffffff" : shell.accentColor

                    Text {
                        id: instTxt
                        anchors.centerIn: parent
                        text: shell.deInstallBusy
                              ? "Working\u2026"
                              : (shell.deSessionInstalled ? "Reinstall Session (A)" : "Install Desktop Session (A)")
                        color: root.focusIdx === 0 ? "#090c12" : shell.fgColor
                        font.pixelSize: 13
                        font.weight: Font.Bold
                    }

                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            root.focusIdx = 0
                            root._activate(0)
                        }
                    }
                }

                Rectangle {
                    visible: shell.deSessionInstalled
                    height: 42
                    width: uninstTxt.implicitWidth + 26
                    radius: 11
                    color: root.focusIdx === 1 ? "#ef4444" : "#26ef4444"
                    border.width: root.focusIdx === 1 ? 2 : 1
                    border.color: root.focusIdx === 1 ? "#ffffff" : "#f87171"

                    Text {
                        id: uninstTxt
                        anchors.centerIn: parent
                        text: "Uninstall Session"
                        color: "#ffffff"
                        font.pixelSize: 13
                        font.weight: Font.Bold
                    }

                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            root.focusIdx = 1
                            root._activate(1)
                        }
                    }
                }

                Rectangle {
                    readonly property int closeIdx: shell.deSessionInstalled ? 2 : 1
                    height: 42
                    width: 110
                    radius: 11
                    color: root.focusIdx === closeIdx ? "#33ffffff" : shell.glassColor
                    border.width: root.focusIdx === closeIdx ? 2 : 1
                    border.color: root.focusIdx === closeIdx ? "#ffffff" : shell.glassBorderColor

                    Text {
                        anchors.centerIn: parent
                        text: "Close (B)"
                        color: shell.fgColor
                        font.pixelSize: 13
                        font.weight: Font.DemiBold
                    }

                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: shell.closeDesktopSessionModal()
                    }
                }
            }
        }
    }
}
