import QtQuick

Item {
    id: root
    visible: shell.steamSilentGuardOpen
    anchors.fill: parent
    z: 94
    focus: visible

    property int focusIdx: 0  // 0 = Back Up & Configure Steam, 1 = Skip / Leave Untouched

    onVisibleChanged: {
        if (visible) {
            focusIdx = 0
        }
    }

    function _handleNav(action) {
        if (action === "left") {
            focusIdx = 0
        } else if (action === "right") {
            focusIdx = 1
        } else if (action === "b") {
            shell.declineSteamSilentConfigGuard()
        } else if (action === "a") {
            if (focusIdx === 0) {
                shell.acceptSteamSilentConfigGuard()
            } else {
                shell.declineSteamSilentConfigGuard()
            }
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

    Keys.onEscapePressed: shell.declineSteamSilentConfigGuard()
    Keys.onLeftPressed: root.focusIdx = 0
    Keys.onRightPressed: root.focusIdx = 1
    Keys.onReturnPressed: root._handleNav("a")
    Keys.onEnterPressed: root._handleNav("a")
    Keys.onSpacePressed: root._handleNav("a")

    Rectangle {
        anchors.fill: parent
        color: Qt.rgba(0.02, 0.03, 0.06, 0.84)
        MouseArea {
            anchors.fill: parent
            onClicked: shell.declineSteamSilentConfigGuard()
        }
    }

    Rectangle {
        anchors.centerIn: parent
        width: Math.min(parent.width - 64, 620)
        height: Math.min(parent.height - 64, col.implicitHeight + 52)
        radius: 20
        color: shell.surfaceColor
        border.width: 2
        border.color: shell.accentColor

        MouseArea { anchors.fill: parent }

        Column {
            id: col
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.margins: 26
            spacing: 14

            Text {
                width: parent.width
                text: "Keep Steam Silent in the Background?"
                color: shell.fgColor
                font.pixelSize: 22
                font.weight: Font.Bold
                wrapMode: Text.WordWrap
            }

            Text {
                width: parent.width
                text: "When Steam starts closed, Steam's default settings can open fullscreen Big Picture on top of BuildSlateOS. With your permission, BuildSlateOS will back up your Steam config files first and configure Steam to start minimized without Big Picture:"
                color: shell.fg2Color
                font.pixelSize: 13
                wrapMode: Text.WordWrap
            }

            Rectangle {
                width: parent.width
                height: detailCol.implicitHeight + 20
                radius: 12
                color: shell.baseColor
                border.width: 1
                border.color: shell.glassBorderColor

                Column {
                    id: detailCol
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: 10
                    spacing: 6

                    Text {
                        width: parent.width
                        text: "Changes applied (only after creating a *.buildui-backup.vdf backup beside each file):"
                        color: shell.accentColor
                        font.pixelSize: 12
                        font.weight: Font.Bold
                        wrapMode: Text.WordWrap
                    }

                    Text {
                        width: parent.width
                        text: "\u2022  StartupMode = 0  (disable Big Picture on startup)\n"
                              + "\u2022  BigPictureInForeground = 0  (prevent Big Picture taking focus)\n"
                              + "\u2022  StartMinimized = 1  (start Steam silently in tray / background)"
                        color: shell.fgColor
                        font.pixelSize: 11
                        font.family: "monospace"
                        wrapMode: Text.WordWrap
                    }

                    Text {
                        visible: shell.steamSilentConfigFiles && shell.steamSilentConfigFiles.length > 0
                        width: parent.width
                        text: "Steam files detected (" + (shell.steamSilentConfigFiles ? shell.steamSilentConfigFiles.length : 0) + "):\n"
                              + (shell.steamSilentConfigFiles ? shell.steamSilentConfigFiles.join("\n") : "")
                        color: shell.fg2Color
                        font.pixelSize: 10
                        font.family: "monospace"
                        wrapMode: Text.WrapAnywhere
                    }
                }
            }

            Text {
                width: parent.width
                text: "Your original files are preserved as *.buildui-backup.vdf. You can revisit this anytime in Settings."
                color: shell.fg2Color
                font.pixelSize: 11
                wrapMode: Text.WordWrap
            }

            Row {
                spacing: 12

                Rectangle {
                    height: 44
                    width: okTxt.implicitWidth + 32
                    radius: 11
                    color: root.focusIdx === 0 ? shell.accentColor : shell.glassColor
                    border.width: root.focusIdx === 0 ? 2 : 1
                    border.color: root.focusIdx === 0 ? "#ffffff" : shell.accentColor

                    Text {
                        id: okTxt
                        anchors.centerIn: parent
                        text: "Back Up & Configure Steam (A)"
                        color: root.focusIdx === 0 ? "#090c12" : shell.fgColor
                        font.pixelSize: 13
                        font.weight: Font.Bold
                    }

                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            root.focusIdx = 0
                            shell.acceptSteamSilentConfigGuard()
                        }
                    }
                }

                Rectangle {
                    height: 44
                    width: skipTxt.implicitWidth + 32
                    radius: 11
                    color: root.focusIdx === 1 ? "#33ffffff" : shell.glassColor
                    border.width: root.focusIdx === 1 ? 2 : 1
                    border.color: root.focusIdx === 1 ? "#ffffff" : shell.glassBorderColor

                    Text {
                        id: skipTxt
                        anchors.centerIn: parent
                        text: "Skip / Leave Untouched (B)"
                        color: shell.fgColor
                        font.pixelSize: 13
                        font.weight: Font.DemiBold
                    }

                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            root.focusIdx = 1
                            shell.declineSteamSilentConfigGuard()
                        }
                    }
                }
            }
        }
    }
}
